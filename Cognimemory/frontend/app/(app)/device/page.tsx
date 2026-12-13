"use client";

import { useQuery } from "@tanstack/react-query";
import { Cpu, HardDrive, Wifi } from "lucide-react";
import { api } from "@/lib/api";
import { Badge, Card, ErrorNote, PageHeader, Spinner, Stat } from "@/components/ui";
import { DevicesPanel } from "@/components/pairing";

type Health = {
  version?: string;
  jobs?: { by_status?: Record<string, number> };
  background_paused?: boolean;
  modules?: Record<string, boolean>;
};

export default function DevicePage() {
  const health = useQuery({ queryKey: ["health"], queryFn: () => api<Health>("/api/health"), refetchInterval: 15_000 });
  const models = useQuery({ queryKey: ["models"], queryFn: () => api<Record<string, unknown>>("/api/models") });
  const jobs = useQuery({ queryKey: ["jobs"], queryFn: () => api<Record<string, unknown>>("/api/jobs") });

  return (
    <>
      <PageHeader title="Device & Models" subtitle="Everything runs on this computer. This page reports what the local engine actually says." />
      {health.isLoading ? <Spinner /> : null}
      {health.error ? <ErrorNote error={health.error} /> : null}
      <div className="grid gap-4 sm:grid-cols-3">
        <Stat label="Backend" value={health.data?.version ?? "unknown"} hint="COMEM local engine" />
        <Stat label="Background work" value={health.data?.background_paused ? "Paused" : "Running"} />
        <Stat label="Modules ready"
          value={Object.values(health.data?.modules ?? {}).filter(Boolean).length}
          hint={`${Object.keys(health.data?.modules ?? {}).length} configured`} />
      </div>
      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <DevicesPanel />
        <Card>
          <h2 className="flex items-center gap-2"><Wifi size={20} className="text-teal" /> Modules</h2>
          <ul className="mt-3 space-y-2">
            {Object.entries(health.data?.modules ?? {}).map(([name, ok]) => (
              <li key={name} className="flex items-center justify-between rounded-xl bg-paper p-3">
                <span>{name.replaceAll("_", " ")}</span>
                <Badge tone={ok ? "teal" : "amber"}>{ok ? "available" : "missing"}</Badge>
              </li>
            ))}
          </ul>
        </Card>
        <Card>
          <h2 className="flex items-center gap-2"><Cpu size={20} className="text-teal" /> Model runtime</h2>
          <pre className="mt-3 max-h-[360px] overflow-auto rounded-xl bg-paper p-3 text-xs">
            {models.data ? JSON.stringify(models.data, null, 2) : models.error ? "Unavailable" : "Loading…"}
          </pre>
        </Card>
        <Card>
          <h2 className="flex items-center gap-2"><HardDrive size={20} className="text-teal" /> Job queue</h2>
          <pre className="mt-3 max-h-[360px] overflow-auto rounded-xl bg-paper p-3 text-xs">
            {jobs.data ? JSON.stringify(jobs.data, null, 2) : jobs.error ? "Unavailable" : "Loading…"}
          </pre>
        </Card>
      </div>
    </>
  );
}
