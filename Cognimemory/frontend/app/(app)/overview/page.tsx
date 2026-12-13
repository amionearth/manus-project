"use client";

import { useQuery } from "@tanstack/react-query";
import { CalendarClock, Camera, MessageCircle, Mic, Plus, Sparkles, UserRound } from "lucide-react";
import Link from "next/link";
import { api, formatWhen, type Dashboard, type EventItem, type Person, type Task } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Spinner, Stat } from "@/components/ui";
import { PublicAccessCard } from "@/components/public-access";

export default function OverviewPage() {
  const dashboard = useQuery({ queryKey: ["dashboard"], queryFn: () => api<Dashboard>("/api/dashboard") });
  const events = useQuery({ queryKey: ["events", 6], queryFn: () => api<EventItem[]>("/api/events?limit=6") });
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/people") });
  const tasks = useQuery({ queryKey: ["tasks"], queryFn: () => api<Task[]>("/api/tasks") });
  const loading = dashboard.isLoading || events.isLoading;
  const error = dashboard.error ?? events.error ?? people.error ?? tasks.error;
  const upcoming = (tasks.data ?? []).filter((t) => t.status === "pending" || t.status === "scheduled").slice(0, 5);
  const unknown = (people.data ?? []).filter((p) => p.status === "candidate" || p.status === "unknown");

  return (
    <>
      <PageHeader title="Today" subtitle="A calm view of what happened, what is coming, and who is nearby."
        action={<Link href="/ask" className="btn btn-primary"><Sparkles size={18} /> Ask Memory</Link>} />
      {error ? <ErrorNote error={error} /> : null}
      {loading ? <Spinner label="Loading today's memories…" /> : null}
      <PublicAccessCard />
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Stat label="Events today" value={dashboard.data?.today_events?.length ?? events.data?.length ?? 0}
          hint="Captured on this computer" />
        <Stat label="People today"
          value={Array.isArray(dashboard.data?.people_today)
            ? dashboard.data.people_today.length
            : typeof dashboard.data?.people_today === "number"
              ? dashboard.data.people_today
              : people.data?.length ?? 0} />
        <Stat label="Upcoming reminders" value={upcoming.length} hint="Managed by the local scheduler" />
        <Stat label="Awaiting a name" value={unknown.length} hint="Unknown faces and voices" />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-[2fr_1fr]">
        <Card>
          <div className="mb-4 flex items-center justify-between">
            <h2>Recent memories</h2>
            <Link href="/timeline" className="muted">View all</Link>
          </div>
          {events.isLoading ? <Spinner /> : null}
          {events.data && events.data.length === 0 ? (
            <EmptyState title="No memories yet">
              Capture a conversation or a photo from the phone, or use Remember This to add the first memory.
            </EmptyState>
          ) : null}
          <ul className="divide-y divide-line">
            {(events.data ?? []).map((event) => (
              <li key={event.event_id} className="py-4">
                <Link href={`/timeline/${event.event_id}`} className="font-semibold hover:text-teal">
                  {event.title ?? event.summary ?? "Memory event"}
                </Link>
                <p className="muted mt-1">
                  {formatWhen(event.occurred_at)}
                  {Array.isArray(event.people) && event.people.length
                    ? ` · ${event.people.map((p) => p.display_name ?? p.name ?? "Unknown").join(", ")}`
                    : typeof event.people === "number" && event.people > 0 ? ` · ${event.people} people` : ""}
                </p>
              </li>
            ))}
          </ul>
        </Card>

        <div className="space-y-6">
          <Card>
            <div className="mb-3 flex items-center gap-2">
              <CalendarClock size={20} className="text-teal" />
              <h2>Upcoming</h2>
            </div>
            {upcoming.length === 0 ? <p className="muted">No reminders scheduled.</p> : (
              <ul className="space-y-3">
                {upcoming.map((task) => (
                  <li key={task.task_id} className="rounded-xl bg-teal-soft p-3">
                    <p className="font-medium">{task.title}</p>
                    <p className="muted">{formatWhen(task.due_at_local)}</p>
                  </li>
                ))}
              </ul>
            )}
            <Link href="/tasks" className="btn mt-4 w-full"><Plus size={18} /> Add reminder</Link>
          </Card>
          <Card>
            <h2 className="mb-3">Quick actions</h2>
            <div className="grid grid-cols-2 gap-3">
              <Link href="/ask" className="btn"><Mic size={18} /> Ask</Link>
              <Link href="/photos" className="btn"><Camera size={18} /> Camera</Link>
              <Link href="/family" className="btn"><MessageCircle size={18} /> Family</Link>
              <Link href="/people" className="btn"><UserRound size={18} /> People</Link>
            </div>
          </Card>
        </div>
      </div>

      {unknown.length > 0 ? (
        <Card className="mt-6">
          <div className="mb-3 flex items-center justify-between">
            <h2>Unknown people to name</h2>
            <Badge tone="amber">{unknown.length} waiting</Badge>
          </div>
          <ul className="flex flex-wrap gap-3">
            {unknown.slice(0, 8).map((p) => (
              <li key={p.person_id} className="rounded-xl border border-line px-4 py-3">
                {p.display_name ?? p.name ?? "Unknown person"}
              </li>
            ))}
          </ul>
          <Link href="/people" className="btn mt-4">Review people</Link>
        </Card>
      ) : null}
    </>
  );
}
