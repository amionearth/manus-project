"""Canonical person registry: one person_id shared by voice and face modules."""
from __future__ import annotations

from typing import Any

from .db import Store
from .ids import iso, new_id, utc_now


class RegistryError(ValueError):
    pass


class PersonRegistry:
    def __init__(self, store: Store):
        self.store = store

    # -- people ----------------------------------------------------------
    def create_person(self, name: str, relation: str = "", *, status: str = "confirmed",
                      consent: str = "unknown", consent_source: str = "", notes: str = "",
                      actor: str | None = None) -> dict[str, Any]:
        if status not in ("confirmed", "candidate", "unknown", "blocked"):
            raise RegistryError(f"bad status {status}")
        person_id = new_id("person")
        now = iso(utc_now())
        self.store.execute(
            "INSERT INTO people(person_id, name, relation, status, consent, consent_source, notes,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (person_id, name.strip(), relation.strip(), status, consent, consent_source, notes, now, now),
        )
        self.store.audit("person.created", user_id=actor, object_type="person", object_id=person_id,
                         detail={"name": name, "status": status})
        return self.get(person_id)

    def get(self, person_id: str) -> dict[str, Any] | None:
        row = self.store.one("SELECT * FROM people WHERE person_id=?", (person_id,))
        return dict(row) if row else None

    def find_by_name(self, name: str) -> list[dict[str, Any]]:
        rows = self.store.query("SELECT * FROM people WHERE lower(name)=lower(?)", (name.strip(),))
        return [dict(r) for r in rows]

    def rename(self, person_id: str, name: str, relation: str | None = None,
               *, actor: str | None = None) -> dict[str, Any]:
        person = self.get(person_id)
        if not person:
            raise RegistryError(f"unknown person_id: {person_id}")
        old = person["name"]
        new_rel = person["relation"] if relation is None else relation
        now = iso(utc_now())
        self.store.execute(
            "UPDATE people SET name=?, relation=?, status='confirmed', updated_at=? WHERE person_id=?",
            (name.strip(), new_rel, now, person_id),
        )
        if old and old != name.strip():
            self.store.execute(
                "INSERT OR IGNORE INTO person_aliases(person_id, alias, created_at) VALUES (?,?,?)",
                (person_id, old, now),
            )
        self.store.audit("person.renamed", user_id=actor, object_type="person", object_id=person_id,
                         detail={"from": old, "to": name})
        updated = self.get(person_id) or {}
        updated["display_label"] = self.display_label(updated)
        return updated

    def display_label(self, person: dict[str, Any] | None) -> str:
        if not person:
            return "unknown"
        if person["status"] in ("unknown", "candidate") or not person["name"]:
            return f"Unknown person {person['person_id'][-4:]}"
        if person["relation"]:
            return f"{person['name']} ({person['relation']})"
        return person["name"]

    # -- cross-modal links ----------------------------------------------
    def link(self, person_id: str, module: str, external_id: str, *, external_label: str = "",
             confidence: float = 1.0, status: str = "candidate", actor: str | None = None) -> dict[str, Any]:
        if module not in ("voice", "face"):
            raise RegistryError("module must be voice or face")
        if status not in ("candidate", "confirmed", "rejected"):
            raise RegistryError("bad link status")
        if not self.get(person_id):
            raise RegistryError(f"unknown person_id: {person_id}")
        existing = self.store.one("SELECT * FROM identity_links WHERE module=? AND external_id=?",
                                  (module, external_id))
        now = iso(utc_now())
        if existing:
            if existing["person_id"] != person_id and existing["status"] == "confirmed" and status == "confirmed":
                raise RegistryError(
                    f"{module} id {external_id} is already confirmed for {existing['person_id']}; "
                    "unlink it first"
                )
            self.store.execute(
                "UPDATE identity_links SET person_id=?, external_label=?, confidence=?, status=?,"
                " confirmed_by=?, confirmed_at=? WHERE link_id=?",
                (person_id, external_label, confidence, status, actor if status == "confirmed" else None,
                 now if status == "confirmed" else None, existing["link_id"]),
            )
            link_id = existing["link_id"]
        else:
            link_id = new_id("link")
            self.store.execute(
                "INSERT INTO identity_links(link_id, person_id, module, external_id, external_label,"
                " confidence, status, confirmed_by, confirmed_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (link_id, person_id, module, external_id, external_label, confidence, status,
                 actor if status == "confirmed" else None, now if status == "confirmed" else None, now),
            )
        self.store.audit("identity.linked", user_id=actor, object_type="identity_link", object_id=link_id,
                         detail={"module": module, "external_id": external_id, "person_id": person_id,
                                 "status": status})
        if status == "confirmed":
            # A caregiver-confirmed identity link with a real name promotes the person
            # from candidate/unknown so the assistant may name them.
            person = self.get(person_id)
            if person and person["name"] and person["status"] in ("candidate", "unknown"):
                self.store.execute(
                    "UPDATE people SET status='confirmed', updated_at=? WHERE person_id=?",
                    (now, person_id))
                self.store.audit("person.confirmed", user_id=actor, object_type="person",
                                 object_id=person_id, detail={"via": f"{module}:{external_id}"})
        return dict(self.store.one("SELECT * FROM identity_links WHERE link_id=?", (link_id,)))

    def resolve(self, module: str, external_id: str, *, confirmed_only: bool = True) -> str | None:
        sql = "SELECT person_id FROM identity_links WHERE module=? AND external_id=?"
        params: list[Any] = [module, external_id]
        if confirmed_only:
            sql += " AND status='confirmed'"
        row = self.store.one(sql, params)
        return row["person_id"] if row else None

    def unlink(self, link_id: str, *, actor: str | None = None) -> None:
        row = self.store.one("SELECT * FROM identity_links WHERE link_id=?", (link_id,))
        if not row:
            raise RegistryError(f"unknown link {link_id}")
        self.store.execute("DELETE FROM identity_links WHERE link_id=?", (link_id,))
        self.store.audit("identity.unlinked", user_id=actor, object_type="identity_link", object_id=link_id,
                         detail=dict(row))

    def links_for(self, person_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.store.query(
            "SELECT * FROM identity_links WHERE person_id=? ORDER BY module", (person_id,))]

    def duplicates(self) -> list[dict[str, Any]]:
        """Same normalized name on two records: candidates, never auto-merged."""
        rows = self.store.query(
            "SELECT lower(name) AS n, GROUP_CONCAT(person_id) AS ids, COUNT(*) AS c FROM people"
            " WHERE name<>'' GROUP BY lower(name) HAVING c>1")
        return [dict(r) for r in rows]

    # -- views -----------------------------------------------------------
    def list_people(self, *, include_unknown: bool = True) -> list[dict[str, Any]]:
        sql = ("SELECT p.*,"
               " (SELECT COUNT(*) FROM event_people ep WHERE ep.person_id=p.person_id) AS encounters,"
               " (SELECT MAX(e.occurred_at) FROM event_people ep JOIN events e ON e.event_id=ep.event_id"
               "  WHERE ep.person_id=p.person_id) AS last_seen"
               " FROM people p")
        if not include_unknown:
            sql += " WHERE p.status<>'unknown'"
        sql += " ORDER BY p.status, p.name"
        out = []
        for r in self.store.query(sql):
            d = dict(r)
            d["display_label"] = self.display_label(d)
            d["links"] = self.links_for(d["person_id"])
            out.append(d)
        return out

    def profile(self, person_id: str) -> dict[str, Any]:
        person = self.get(person_id)
        if not person:
            raise RegistryError(f"unknown person_id: {person_id}")
        person["display_label"] = self.display_label(person)
        person["links"] = self.links_for(person_id)
        person["events"] = [dict(r) for r in self.store.query(
            "SELECT e.* FROM event_people ep JOIN events e ON e.event_id=ep.event_id"
            " WHERE ep.person_id=? ORDER BY e.occurred_at DESC LIMIT 50", (person_id,))]
        person["aliases"] = [r["alias"] for r in self.store.query(
            "SELECT alias FROM person_aliases WHERE person_id=?", (person_id,))]
        return person

    def merge(self, duplicate_id: str, canonical_id: str, *, actor: str | None = None) -> dict[str, Any]:
        """Move links/events from duplicate to canonical, then mark duplicate blocked."""
        if duplicate_id == canonical_id:
            raise RegistryError("cannot merge a person into themselves")
        if not self.get(duplicate_id) or not self.get(canonical_id):
            raise RegistryError("both person ids must exist")
        now = iso(utc_now())
        with self.store.transaction():
            self.store.execute(
                "UPDATE identity_links SET person_id=?, status='confirmed', confirmed_by=?, confirmed_at=?"
                " WHERE person_id=?", (canonical_id, actor, now, duplicate_id))
            for r in self.store.query("SELECT event_id FROM event_people WHERE person_id=?", (duplicate_id,)):
                self.store.execute(
                    "INSERT OR IGNORE INTO event_people(event_id, person_id, status, confidence)"
                    " VALUES (?,?,'candidate',0.0)", (r["event_id"], canonical_id))
            self.store.execute("DELETE FROM event_people WHERE person_id=?", (duplicate_id,))
            self.store.execute(
                "UPDATE people SET status='blocked', notes=notes || ? , updated_at=? WHERE person_id=?",
                (f"\nmerged into {canonical_id}", now, duplicate_id))
        self.store.audit("person.merged", user_id=actor, object_type="person", object_id=duplicate_id,
                         detail={"into": canonical_id})
        return self.profile(canonical_id)
