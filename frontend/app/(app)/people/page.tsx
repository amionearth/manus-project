"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { UserPlus, Users } from "lucide-react";
import { api, type Person } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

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
                <p className="muted mt-2">{p.encounter_count ?? 0} encounters</p>
                <button className="btn mt-3 !min-h-10 !py-2" onClick={() => askName(p)}>Edit name</button>
              </div>
            ))}
          </div>
        )}
      </Card>
    </>
  );
}
