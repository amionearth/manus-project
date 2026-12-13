"use client";

import { useQuery } from "@tanstack/react-query";
import { BookHeart, CalendarClock, Images, MessageCircle, Sparkles, Users } from "lucide-react";
import Link from "next/link";
import { api, formatWhen, type Dashboard, type Person, type Task, type User } from "@/lib/api";

const QUICK = [
  { href: "/portal/assistant", label: "Talk to the assistant", hint: "Ask about today, or leave a reminder", icon: Sparkles },
  { href: "/portal/memories", label: "Memories", hint: "Everything remembered so far", icon: BookHeart },
  { href: "/portal/photos", label: "Photos", hint: "Add photos and check who was seen", icon: Images },
  { href: "/portal/reminders", label: "Reminders", hint: "What is coming up next", icon: CalendarClock },
  { href: "/portal/people", label: "People", hint: "Family and friends in their life", icon: Users },
  { href: "/portal/messages", label: "Messages", hint: "Leave a note for the family", icon: MessageCircle },
];

export default function PortalHome() {
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/api/auth/me"), retry: false });
  const dash = useQuery({ queryKey: ["dashboard"], queryFn: () => api<Dashboard>("/api/dashboard") });
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/people") });
  const tasks = useQuery({ queryKey: ["tasks"], queryFn: () => api<Task[]>("/api/tasks") });
  const messages = useQuery({
    queryKey: ["messages"],
    queryFn: () => api<{ session_id: string; messages: PortalMessage[] }>("/api/family/messages"),
  });

  const todayEvents = dash.data?.today_events?.length ?? 0;
  const openTasks = (tasks.data ?? []).filter((t) => t.status === "pending");
  const nextTasks = [...openTasks]
    .sort((a, b) => String(a.due_at_utc ?? "").localeCompare(String(b.due_at_utc ?? "")))
    .slice(0, 3);
  const lastMessages = [...(messages.data?.messages ?? [])].slice(-2).reverse();
  const name = me.data?.display_name || me.data?.username || "there";

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-3xl">Hello, {name}</h1>
        <p className="muted mt-1">
          This is your family view of Cognimemory. Everything you see comes from the household computer —
          nothing is sent to a cloud service.
        </p>
      </header>

      <section className="grid gap-4 sm:grid-cols-3">
        <div className="card">
          <p className="muted">Remembered today</p>
          <p className="mt-1 text-3xl font-semibold">{todayEvents}</p>
          <Link href="/portal/memories" className="mt-2 inline-block text-teal underline">
            Open memories
          </Link>
        </div>
        <div className="card">
          <p className="muted">Open reminders</p>
          <p className="mt-1 text-3xl font-semibold">{openTasks.length}</p>
          <Link href="/portal/reminders" className="mt-2 inline-block text-teal underline">
            Open reminders
          </Link>
        </div>
        <div className="card">
          <p className="muted">People in their life</p>
          <p className="mt-1 text-3xl font-semibold">{(people.data ?? []).length}</p>
          <Link href="/portal/people" className="mt-2 inline-block text-teal underline">
            Open people
          </Link>
        </div>
      </section>

      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {QUICK.map(({ href, label, hint, icon: Icon }) => (
          <Link key={href} href={href} className="card flex items-start gap-3 transition hover:border-teal">
            <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-teal/10 text-teal">
              <Icon size={22} />
            </span>
            <span>
              <span className="block text-lg font-medium">{label}</span>
              <span className="block text-[15px] text-ink/60">{hint}</span>
            </span>
          </Link>
        ))}
      </section>

      <section className="grid gap-4 lg:grid-cols-2">
        <div className="card">
          <h2 className="text-xl">Coming up next</h2>
          {nextTasks.length === 0 ? (
            <p className="muted mt-2">No open reminders right now.</p>
          ) : (
            <ul className="mt-3 space-y-2">
              {nextTasks.map((t) => (
                <li key={t.task_id} className="rounded-xl bg-paper p-3">
                  <p className="font-medium">{t.title}</p>
                  <p className="text-[14px] text-ink/60">
                    {t.all_day ? "All day" : formatWhen(t.due_at_local || t.due_at_utc) || "No time set"}
                    {t.created_by_name ? ` · added by ${t.created_by_name}` : ""}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="card">
          <h2 className="text-xl">Latest messages</h2>
          {lastMessages.length === 0 ? (
            <p className="muted mt-2">No messages yet.</p>
          ) : (
            <ul className="mt-3 space-y-2">
              {lastMessages.map((m) => (
                <li key={m.message_id} className="rounded-xl bg-paper p-3">
                  <p className="text-[14px] text-ink/60">
                    {m.sender_name || (m.role === "patient" ? "The person you care for" : "Family")} ·{" "}
                    {m.created_at_local || formatWhen(m.created_at)}
                  </p>
                  <p>{m.text || m.body || ""}</p>
                </li>
              ))}
            </ul>
          )}
          <Link href="/portal/messages" className="mt-3 inline-block text-teal underline">
            Leave a message
          </Link>
        </div>
      </section>
    </div>
  );
}

type PortalMessage = {
  message_id: string;
  text?: string;
  body?: string;
  sender_name?: string | null;
  role?: string;
  created_at?: string;
  created_at_local?: string;
};
