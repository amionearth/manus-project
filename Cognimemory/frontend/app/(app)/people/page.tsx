"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, FolderOpen, Link2, ScanFace, UserPlus, Users } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, type Person } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";
import { InviteLinks } from "@/components/invites";

function AccessLink({ username, disabled }: { username: string; disabled?: boolean }) {
  const [origin, setOrigin] = useState("");
  const [copied, setCopied] = useState(false);
  useEffect(() => setOrigin(window.location.origin), []);
  const href = `${origin || ""}/login?user=${encodeURIComponent(username)}`;

  async function copy() {
    try {
      await navigator.clipboard.writeText(href);
    } catch {
      window.prompt("Copy this link", href);
      return;
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  }

  return (
    <div className="mt-2 rounded-lg bg-paper px-2.5 py-2">
      <p className="flex items-center gap-1 text-[13px] font-medium uppercase tracking-wide text-teal">
        <Link2 size={13} /> Sign-in link
        {disabled ? <span className="ml-1 normal-case text-[#7a4d0c]">(account disabled)</span> : null}
      </p>
      <div className="mt-1 flex items-center gap-2">
        <a href={href} className="break-all text-[13px] leading-snug text-teal underline" title={href}>
          {href}
        </a>
        <button
          type="button"
          onClick={copy}
          className="btn !min-h-8 shrink-0 self-start !px-2 !py-1 text-[13px]"
          aria-label={`Copy sign-in link for ${username}`}
        >
          {copied ? <Check size={14} /> : <Copy size={14} />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
    </div>
  );
}

type FolderManifest = {
  folder?: string;
  person?: { person_id: string; name?: string; display_name?: string };
  files?: string[];
  counts?: Record<string, number>;
};

function PersonActions({ person }: { person: Person }) {
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [folder, setFolder] = useState<FolderManifest | null>(null);
  const [faceMessage, setFaceMessage] = useState("");

  const enroll = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api<{ faces_enrolled?: number; detail?: string }>(`/api/people/${person.person_id}/face`, {
        method: "POST",
        body: form,
      });
    },
    onSuccess: (data) => {
      setFaceMessage(
        data.faces_enrolled
          ? `Saved. ${data.faces_enrolled} face(s) learned for this person.`
          : "Photo saved. No usable face was found in it — try a clear, front-facing photo.",
      );
      qc.invalidateQueries({ queryKey: ["people"] });
    },
  });

  const loadFolder = useMutation({
    mutationFn: () => api<FolderManifest>(`/api/people/${person.person_id}/folder`),
    onSuccess: (data) => setFolder(data),
  });

  return (
    <div className="mt-3 space-y-2">
      <div className="flex flex-wrap gap-2">
        <button className="btn !min-h-10 !py-2" onClick={() => input.current?.click()} disabled={enroll.isPending}>
          <ScanFace size={16} /> {enroll.isPending ? "Learning face…" : "Add face photo"}
        </button>
        <button className="btn !min-h-10 !py-2" onClick={() => loadFolder.mutate()} disabled={loadFolder.isPending}>
          <FolderOpen size={16} /> {loadFolder.isPending ? "Opening…" : "Show folder"}
        </button>
      </div>
      <input
        ref={input}
        type="file"
        accept="image/*"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) enroll.mutate(file);
          e.target.value = "";
        }}
      />
      {faceMessage ? <p className="muted text-sm">{faceMessage}</p> : null}
      {enroll.error ? <ErrorNote error={enroll.error} /> : null}
      {loadFolder.error ? <ErrorNote error={loadFolder.error} /> : null}
      {folder ? (
        <div className="rounded-lg bg-paper px-3 py-2 text-sm">
          <p className="font-medium">This person&apos;s folder</p>
          <p className="break-all">{folder.folder}</p>
          {folder.counts ? (
            <p className="muted">
              {Object.entries(folder.counts)
                .map(([key, value]) => `${value} ${key.replaceAll("_", " ")}`)
                .join(" · ")}
            </p>
          ) : null}
          <p className="muted">Media stays in the shared library; the folder holds references, not copies.</p>
        </div>
      ) : null}
    </div>
  );
}

export default function PeoplePage() {
  const qc = useQueryClient();
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/people") });
  const rename = useMutation({
    mutationFn: ({ id, name, relation }: { id: string; name: string; relation?: string }) =>
      api(`/api/people/${id}/rename`, {
        method: "POST",
        body: JSON.stringify({ name, relation: relation ?? "" }),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["people"] }),
  });

  function askName(person: Person) {
    const name = window.prompt("Name this person", person.display_name ?? person.name ?? "");
    if (!name) return;
    const relation = window.prompt("Relationship to the patient (optional)", person.relation ?? "") ?? "";
    rename.mutate({ id: person.person_id, name, relation });
  }

  const unknown = (people.data ?? []).filter((p) => p.status !== "confirmed");
  const known = (people.data ?? []).filter((p) => p.status === "confirmed");

  return (
    <>
      <PageHeader title="People" subtitle="One canonical profile per person, linked across voice and face. Names are only set by a caregiver." />
      {people.isLoading ? <Spinner /> : null}
      {people.error ? <ErrorNote error={people.error} /> : null}
      {rename.error ? <ErrorNote error={rename.error} /> : null}
      <InviteLinks />
      {people.data && people.data.length === 0 ? (
        <EmptyState title="No people yet">People appear here after a face or voice is enrolled or recognised.</EmptyState>
      ) : null}

      {unknown.length > 0 ? (
        <Card className="mb-6">
          <div className="mb-3 flex items-center gap-2">
            <UserPlus size={20} className="text-teal" />
            <h2>Waiting for a name</h2>
            <Badge tone="amber">{unknown.length}</Badge>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            {unknown.map((p) => (
              <div key={p.person_id} className="flex items-center justify-between gap-3 rounded-xl border border-line p-4">
                <div>
                  <p className="font-semibold">{p.display_name ?? p.name ?? "Unknown person"}</p>
                  <p className="muted">{p.status ?? "candidate"}</p>
                </div>
                <button className="btn" onClick={() => askName(p)}>Name person</button>
              </div>
            ))}
          </div>
        </Card>
      ) : null}

      <Card>
        <div className="mb-4 flex items-center gap-2">
          <Users size={20} className="text-teal" />
          <h2>Known people</h2>
        </div>
        {known.length === 0 ? <p className="muted">No confirmed people yet.</p> : (
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {known.map((p) => (
              <div key={p.person_id} className="rounded-xl border border-line p-4">
                <p className="text-lg font-semibold">{p.display_name ?? p.name ?? "Unnamed"}</p>
                <p className="muted">{p.relation || "Relationship not recorded"}</p>
                {p.account ? (
                  <AccessLink username={p.account.username} disabled={p.account.disabled} />
                ) : null}
                <p className="muted mt-2">{p.encounter_count ?? 0} encounters</p>
                <PersonActions person={p} />
                <button className="btn mt-3 !min-h-10 !py-2" onClick={() => askName(p)}>Edit name</button>
              </div>
            ))}
          </div>
        )}
        <p className="muted mt-4">
          A sign-in link opens this app with that person&apos;s username already filled in. Each person still
          needs their own password, and the link only works on a computer that can reach this app.
        </p>
      </Card>
    </>
  );
}
