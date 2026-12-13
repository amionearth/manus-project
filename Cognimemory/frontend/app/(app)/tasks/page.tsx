"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlarmClock, Check, Clock, Plus } from "lucide-react";
import { useState } from "react";
import { api, type Task } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

export default function TasksPage() {
  const qc = useQueryClient();
  const [title, setTitle] = useState("");
  const [due, setDue] = useState("");
  const tasks = useQuery({ queryKey: ["tasks"], queryFn: () => api<Task[]>("/api/tasks") });
  const refresh = () => qc.invalidateQueries({ queryKey: ["tasks"] });
  const create = useMutation({
    mutationFn: () =>
      api("/api/tasks", {
        method: "POST",
        body: JSON.stringify({ title, due_local: due ? new Date(due).toISOString() : null, notes: "" }),
      }),
    onSuccess: () => {
      setTitle("");
      setDue("");
      refresh();
    },
  });
  const ack = useMutation({
    mutationFn: (id: string) => api(`/api/tasks/${id}/ack`, { method: "POST", body: JSON.stringify({ kind: "acknowledged" }) }),
    onSuccess: refresh,
  });
  const snooze = useMutation({
    mutationFn: (id: string) => api(`/api/tasks/${id}/snooze`, { method: "POST", body: JSON.stringify({ minutes: 15 }) }),
    onSuccess: refresh,
  });
  const rows = tasks.data ?? [];
  const groups: [string, Task[]][] = [
    ["Due now", rows.filter((t) => t.status === "due" || t.status === "pending")],
    ["Upcoming", rows.filter((t) => t.status === "scheduled")],
    ["Needs scheduling", rows.filter((t) => t.status === "needs_scheduling")],
    ["Completed", rows.filter((t) => t.status === "acknowledged" || t.status === "completed")],
  ];

  return (
    <>
      <PageHeader title="Tasks & Reminders" subtitle="Reminders are scheduled by the backend, not by this browser. Medical schedules are never guessed." />
      <Card className="mb-6">
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => {
          e.preventDefault();
          if (title.trim()) create.mutate();
        }}>
          <label className="min-w-[240px] flex-1">
            <span className="mb-1 block font-medium">New reminder</span>
            <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Call Anil" required />
          </label>
          <label>
            <span className="mb-1 block font-medium">When</span>
            <input className="input" type="datetime-local" value={due} onChange={(e) => setDue(e.target.value)} />
          </label>
          <button className="btn btn-primary btn-big" disabled={create.isPending}>
            <Plus size={18} /> Add reminder
          </button>
        </form>
        {create.error ? <div className="mt-3"><ErrorNote error={create.error} /></div> : null}
      </Card>
      {tasks.isLoading ? <Spinner /> : null}
      {tasks.error ? <ErrorNote error={tasks.error} /> : null}
      {tasks.data && rows.length === 0 ? <EmptyState title="No reminders yet">Add one above, or let Cognimemory find commitments in conversations.</EmptyState> : null}
      <div className="space-y-6">
        {groups.filter(([, list]) => list.length > 0).map(([label, list]) => (
          <Card key={label}>
            <div className="mb-3 flex items-center gap-2">
              <AlarmClock size={20} className="text-teal" />
              <h2>{label}</h2>
              <Badge tone="muted">{list.length}</Badge>
            </div>
            <ul className="divide-y divide-line">
              {list.map((task) => (
                <li key={task.task_id} className="flex flex-wrap items-center justify-between gap-3 py-4">
                  <div>
                    <p className="text-lg font-medium">{task.title}</p>
                    <p className="muted">{task.due_at_local ?? "No time set"} · {task.status.replaceAll("_", " ")}</p>
                  </div>
                  <div className="flex gap-2">
                    <button className="btn !min-h-10 !py-2" onClick={() => ack.mutate(task.task_id)}><Check size={16} /> Done</button>
                    <button className="btn !min-h-10 !py-2" onClick={() => snooze.mutate(task.task_id)}><Clock size={16} /> 15 min</button>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        ))}
      </div>
    </>
  );
}
