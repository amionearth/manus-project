"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlarmClock, Check, Clock, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, formatWhen, type Task } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

function when(task: Task) {
  if (!task.due_at_local) return "No time set";
  if (task.all_day) return `${formatWhen(task.due_at_local, { withTime: false })} · all day`;
  const label = formatWhen(task.due_at_local);
  return task.recurrence ? `${label} · every ${task.recurrence === "daily" ? "day" : "week"}` : label;
}

export default function TasksPage() {
  const qc = useQueryClient();
  const [title, setTitle] = useState("");
  const [due, setDue] = useState("");
  const tasks = useQuery({
    queryKey: ["tasks"],
    queryFn: () => api<Task[]>("/api/tasks"),
    refetchInterval: 15_000,
  });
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
  const remove = useMutation({
    mutationFn: (id: string) => api(`/api/tasks/${id}/cancel`, { method: "POST" }),
    onSuccess: refresh,
  });
  const edit = useMutation({
    mutationFn: ({ id, due_local }: { id: string; due_local: string }) =>
      api(`/api/tasks/${id}`, { method: "PATCH", body: JSON.stringify({ due_local }) }),
    onSuccess: refresh,
  });

  const rows = tasks.data ?? [];
  const isOpen = (t: Task) => ["pending", "delivered", "snoozed"].includes(t.status);
  const groups: [string, Task[]][] = [
    ["Ready now", rows.filter((t) => t.status === "delivered" || t.status === "snoozed")],
    ["Upcoming", rows.filter((t) => t.status === "pending")],
    ["Needs a time", rows.filter((t) => t.status === "needs_scheduling")],
    ["Finished", rows.filter((t) => ["completed", "dismissed", "cancelled", "missed"].includes(t.status))],
  ];

  function changeTime(task: Task) {
    const current = task.due_at_local ? task.due_at_local.slice(0, 16) : "";
    const value = window.prompt("New date and time (YYYY-MM-DDTHH:MM)", current);
    if (!value) return;
    const dt = new Date(value);
    if (Number.isNaN(dt.getTime())) {
      alert("That date could not be read. Please use YYYY-MM-DDTHH:MM.");
      return;
    }
    edit.mutate({ id: task.task_id, due_local: dt.toISOString() });
  }

  return (
    <>
      <PageHeader title="Tasks & Reminders" subtitle="The same reminders the assistant creates — scheduled by the backend, never by this browser." />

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
        <p className="muted mt-3 text-[14px]">
          You can also just tell the assistant: “Remind me to call Anil tomorrow at 5 pm.” It asks for a time when one is missing.
        </p>
      </Card>

      {tasks.isLoading ? <Spinner /> : null}
      {tasks.error ? <ErrorNote error={tasks.error} /> : null}
      {remove.error ? <ErrorNote error={remove.error} /> : null}
      {tasks.data && rows.length === 0 ? (
        <EmptyState title="No reminders yet">Add one above, or ask the assistant to remember something for you.</EmptyState>
      ) : null}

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
                    <p className="muted">
                      {when(task)} · {task.status.replaceAll("_", " ")}
                      {task.created_by_name ? ` · added by ${task.created_by_name}` : ""}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {isOpen(task) ? (
                      <>
                        <button className="btn !min-h-10 !py-2" onClick={() => ack.mutate(task.task_id)}>
                          <Check size={16} /> Done
                        </button>
                        <button className="btn !min-h-10 !py-2" onClick={() => snooze.mutate(task.task_id)}>
                          <Clock size={16} /> 15 min
                        </button>
                        <button className="btn !min-h-10 !py-2" onClick={() => changeTime(task)}>
                          <Pencil size={16} /> Change time
                        </button>
                        <button
                          className="btn !min-h-10 !py-2"
                          onClick={() => {
                            if (window.confirm(`Cancel the reminder “${task.title}”?`)) remove.mutate(task.task_id);
                          }}
                        >
                          <Trash2 size={16} /> Cancel
                        </button>
                      </>
                    ) : null}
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
