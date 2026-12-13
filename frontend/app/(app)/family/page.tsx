"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Send } from "lucide-react";
import { useState } from "react";
import { api } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

type Message = { message_id: string; role: string; text: string; created_at: string };
type MessagesResponse = { session_id: string; messages: Message[] };
const ROLE_LABEL: Record<string, string> = {
  patient: "Patient", family: "Family", caregiver: "Caregiver", AI: "Cognimemory", system: "System",
};

export default function FamilyPage() {
  const qc = useQueryClient();
  const [body, setBody] = useState("");
  const messages = useQuery({ queryKey: ["messages"], queryFn: () => api<MessagesResponse>("/api/family/messages"), refetchInterval: 10_000 });
  const send = useMutation({
    mutationFn: (text: string) => api("/api/family/messages", { method: "POST", body: JSON.stringify({ text }) }),
    onSuccess: () => {
      setBody("");
      qc.invalidateQueries({ queryKey: ["messages"] });
    },
  });
  const items = messages.data?.messages ?? [];

  return (
    <>
      <PageHeader title="Family Messages" subtitle="Messages are stored as evidence and shown to the patient. AI messages are never attributed to the patient." />
      {messages.isLoading ? <Spinner /> : null}
      {messages.error ? <ErrorNote error={messages.error} /> : null}
      <Card>
        {messages.data && items.length === 0 ? (
          <EmptyState title="No messages yet">Send the first message to the family thread.</EmptyState>
        ) : (
          <ul className="space-y-3">
            {items.map((m) => (
              <li key={m.message_id} className="rounded-xl bg-paper p-4">
                <p className="flex items-center gap-2 text-sm font-semibold text-teal">
                  {ROLE_LABEL[m.role] ?? m.role}
                  <Badge tone={m.role === "caregiver" ? "teal" : "amber"}>{m.role}</Badge>
                </p>
                <p className="mt-1 whitespace-pre-wrap">{m.text}</p>
                <p className="muted mt-1 text-xs">{m.created_at?.slice(0, 16).replace("T", " ")}</p>
              </li>
            ))}
          </ul>
        )}
        <form className="mt-5 flex flex-wrap gap-3" onSubmit={(e) => {
          e.preventDefault();
          if (body.trim()) send.mutate(body.trim());
        }}>
          <input className="input flex-1" value={body} onChange={(e) => setBody(e.target.value)} placeholder="Write a message to the family…" />
          <button className="btn btn-primary btn-big" disabled={send.isPending}><Send size={18} /> Send</button>
        </form>
        {send.error ? <div className="mt-3"><ErrorNote error={send.error} /></div> : null}
      </Card>
    </>
  );
}
