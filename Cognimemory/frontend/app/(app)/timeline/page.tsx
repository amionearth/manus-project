"use client";

import { useQuery } from "@tanstack/react-query";
import { CalendarDays, Filter, ImageIcon, Mic2, Users } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { api, type EventItem } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

export default function TimelinePage() {
  const [filter, setFilter] = useState("all");
  const [q, setQ] = useState("");
  const events = useQuery({ queryKey: ["events", 100], queryFn: () => api<EventItem[]>("/api/events?limit=100") });
  const visible = useMemo(() => {
    const rows = events.data ?? [];
    const needle = q.trim().toLowerCase();
    return rows.filter((e) => {
      const hasPhoto = Array.isArray(e.sources) && e.sources.some((s) => s.modality === "photo");
      const hasAudio = Array.isArray(e.sources) && e.sources.some((s) => s.modality === "audio");
      if (filter === "photos" && !hasPhoto) return false;
      if (filter === "audio" && !hasAudio) return false;
      if (!needle) return true;
      const names = Array.isArray(e.people) ? e.people.map((p) => p.display_name ?? p.name).join(" ") : "";
      return `${e.title ?? ""} ${e.summary ?? ""} ${names}`
        .toLowerCase().includes(needle);
    });
  }, [events.data, filter, q]);

  return (
    <>
      <PageHeader title="Memory Timeline" subtitle="Every memory is linked to the original photo or recording. AI descriptions never replace the evidence." />
      <Card className="mb-6">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 text-muted"><Filter size={18} /> Filter</div>
          {[
            ["all", "Everything"],
            ["photos", "Photos"],
            ["audio", "Audio"],
          ].map(([key, label]) => (
            <button key={key} className={`btn !min-h-10 !py-2 ${filter === key ? "btn-primary" : ""}`}
              onClick={() => setFilter(key)}>{label}</button>
          ))}
          <input className="input ml-auto max-w-sm" placeholder="Search summaries and people"
            value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </Card>
      {events.isLoading ? <Spinner label="Loading memories…" /> : null}
      {events.error ? <ErrorNote error={events.error} /> : null}
      {events.data && visible.length === 0 ? (
        <EmptyState title="No memories match">
          Try another filter, or capture a conversation from the phone to create the first memory.
        </EmptyState>
      ) : null}
      <ol className="space-y-4">
        {visible.map((event) => (
          <li key={event.event_id}>
            <Card>
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="muted flex items-center gap-2">
                    <CalendarDays size={16} /> {event.occurred_at ?? "Time not recorded"}
                  </p>
                  <Link href={`/timeline/${event.event_id}`} className="mt-1 block text-xl font-semibold hover:text-teal">
                    {event.title ?? event.summary ?? "Memory event"}
                  </Link>
                  {Array.isArray(event.people) && event.people.length ? (
                    <p className="muted mt-2 flex items-center gap-2">
                      <Users size={16} /> {event.people.map((p) => p.display_name ?? p.name ?? "Unknown").join(", ")}
                    </p>
                  ) : typeof event.people === "number" && event.people > 0 ? (
                    <p className="muted mt-2 flex items-center gap-2"><Users size={16} /> {event.people} people</p>
                  ) : null}
                </div>
                <div className="flex flex-wrap gap-2">
                  {Array.isArray(event.sources) && event.sources.some((s) => s.modality === "photo") ? <Badge><ImageIcon size={14} /> Photo</Badge> : null}
                  {Array.isArray(event.sources) && event.sources.some((s) => s.modality === "audio") ? <Badge><Mic2 size={14} /> Audio</Badge> : null}
                  {typeof event.sources === "number" && event.sources > 0 ? <Badge tone="muted">{event.sources} files</Badge> : null}
                  <Link href={`/timeline/${event.event_id}`} className="btn !min-h-10 !py-2">Open</Link>
                </div>
              </div>
            </Card>
          </li>
        ))}
      </ol>
    </>
  );
}
