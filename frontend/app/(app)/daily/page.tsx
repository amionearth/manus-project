"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api, type EventItem } from "@/lib/api";
import { Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

export default function DailyPage() {
  const events = useQuery({ queryKey: ["events", 40], queryFn: () => api<EventItem[]>("/api/events?limit=40") });
  const byDay = new Map<string, EventItem[]>();
  for (const event of events.data ?? []) {
    const day = event.occurred_at?.slice(0, 10) ?? "Undated";
    byDay.set(day, [...(byDay.get(day) ?? []), event]);
  }

  return (
    <>
      <PageHeader title="Daily Memory Book" subtitle="A gentle day-by-day record built from real events. Nothing is invented when there are no captures." />
      {events.isLoading ? <Spinner /> : null}
      {events.error ? <ErrorNote error={events.error} /> : null}
      {events.data && events.data.length === 0 ? <EmptyState title="The book is empty" /> : null}
      <div className="space-y-6">
        {[...byDay.entries()].map(([day, list]) => (
          <Card key={day}>
            <h2>{day}</h2>
            <ul className="mt-3 divide-y divide-line">
              {list.map((event) => (
                <li key={event.event_id} className="py-3">
                  <Link href={`/timeline/${event.event_id}`} className="font-medium hover:text-teal">
                    {event.title || event.summary || "Memory event"}
                  </Link>
                  <p className="muted">{event.occurred_at?.slice(11, 16) ?? ""}</p>
                </li>
              ))}
            </ul>
          </Card>
        ))}
      </div>
    </>
  );
}
