"use client";

import { useQuery } from "@tanstack/react-query";
import { api, type Dashboard, type Person } from "@/lib/api";
import { Badge, Card, ErrorNote, PageHeader, Spinner, Stat } from "@/components/ui";

export default function InsightsPage() {
  const dashboard = useQuery({ queryKey: ["dashboard"], queryFn: () => api<Dashboard>("/api/dashboard") });
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/people") });
  const jobs = useQuery({ queryKey: ["jobs"], queryFn: () => api<{ by_status?: Record<string, number> }>("/api/jobs") });

  return (
    <>
      <PageHeader title="Insights" subtitle="Patterns from captured evidence only. Missing data is shown as missing, never estimated." />
      {dashboard.isLoading ? <Spinner /> : null}
      {dashboard.error ? <ErrorNote error={dashboard.error} /> : null}
      <div className="grid gap-4 sm:grid-cols-3">
        <Stat label="Events today" value={dashboard.data?.today_events?.length ?? 0} />
        <Stat label="People known" value={people.data?.length ?? 0} />
        <Stat label="Processing jobs"
          value={Object.entries(jobs.data?.by_status ?? {}).map(([k, v]) => `${v} ${k}`).join(", ") || "none"} />
      </div>
      <Card className="mt-6">
        <h2>Who appears most</h2>
        <ul className="mt-3 space-y-2">
          {[...(people.data ?? [])]
            .sort((a, b) => (b.encounter_count ?? 0) - (a.encounter_count ?? 0))
            .slice(0, 8)
            .map((p) => (
              <li key={p.person_id} className="flex items-center justify-between gap-3 rounded-xl bg-paper p-3">
                <span>{p.display_name ?? p.name ?? "Unknown person"}</span>
                <Badge tone="muted">{p.encounter_count ?? 0} encounters</Badge>
              </li>
            ))}
        </ul>
      </Card>
    </>
  );
}
