"use client";

import { useQuery } from "@tanstack/react-query";
import { History, MessageSquarePlus, Pencil, Trash2, Volume2, VolumeX } from "lucide-react";
import { useState } from "react";
import { useChat } from "@/components/chat-provider";
import { Composer, MessageList } from "@/components/conversation";
import { Badge, Card, PageHeader } from "@/components/ui";
import { formatWhen, llmStatus } from "@/lib/api";

const EXAMPLES = [
  "What did Anu bring when she visited?",
  "Who is Rahul?",
  "Remind me to meet my son tomorrow.",
  "What reminders do I have?",
];

export default function AskPage() {
  const chat = useChat();
  const [showHistory, setShowHistory] = useState(true);
  const llm = useQuery({ queryKey: ["llm"], queryFn: llmStatus, staleTime: 60_000 });

  return (
    <>
      <PageHeader
        title="Ask Cognimemory"
        subtitle="A conversation, not a search box. It keeps going while you visit other pages, and it says so when something was never recorded."
      />

      <Card className="mb-4 flex flex-wrap items-center justify-between gap-3 !py-3">
        <div className="flex items-center gap-2 text-[15px]">
          <Badge tone={llm.isLoading ? "teal" : llm.data?.available ? "teal" : "amber"}>
            {llm.isLoading
              ? "Checking local model…"
              : llm.data?.available
                ? `Local model: ${llm.data.model}`
                : "Language model offline"}
          </Badge>
          {chat.pending ? <Badge tone="amber">Waiting: {chat.pending.question}</Badge> : null}
        </div>
        <div className="flex items-center gap-2">
          <button className="btn !min-h-10 !py-2" onClick={() => chat.setSpeak(!chat.speak)}>
            {chat.speak ? <Volume2 size={18} /> : <VolumeX size={18} />} {chat.speak ? "Voice on" : "Voice off"}
          </button>
          <button className="btn !min-h-10 !py-2" onClick={() => setShowHistory((v) => !v)}>
            <History size={18} /> History
          </button>
          <button className="btn btn-primary !min-h-10 !py-2" onClick={() => chat.newConversation()}>
            <MessageSquarePlus size={18} /> New conversation
          </button>
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
        {showHistory ? (
          <Card className="!p-3">
            <h2 className="mb-2 px-1 text-[15px] font-semibold uppercase tracking-wide text-teal">Conversations</h2>
            {chat.sessions.length === 0 ? <p className="muted px-1 text-[14px]">No saved conversations yet.</p> : null}
            <ul className="space-y-1">
              {chat.sessions.map((s) => (
                <li key={s.session_id}>
                  <div
                    className={`group flex items-start gap-1 rounded-lg px-2 py-2 ${
                      s.session_id === chat.sessionId ? "bg-teal/10" : "hover:bg-paper"
                    }`}
                  >
                    <button className="flex-1 text-left" onClick={() => chat.openConversation(s.session_id)}>
                      <span className="block text-[15px] font-medium">{s.title || "Untitled conversation"}</span>
                      <span className="block text-[12px] text-ink/50">{formatWhen(s.updated_at)}</span>
                      {s.pending ? <span className="text-[12px] text-[#7a4d0c]">Waiting: {s.pending.question}</span> : null}
                    </button>
                    <button
                      className="text-ink/40 hover:text-teal"
                      aria-label={`Rename ${s.title || "conversation"}`}
                      onClick={() => {
                        const title = window.prompt("Rename this conversation", s.title || "");
                        if (title) void chat.renameConversation(s.session_id, title);
                      }}
                    >
                      <Pencil size={14} />
                    </button>
                    <button
                      className="text-ink/40 hover:text-coral"
                      aria-label={`Delete ${s.title || "conversation"}`}
                      onClick={() => {
                        if (window.confirm(`Delete the conversation “${s.title || "Untitled"}”? The messages are removed.`)) {
                          void chat.deleteConversation(s.session_id);
                        }
                      }}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        ) : null}

        <div>
          <Card className="min-h-[420px]">
            {chat.messages.length === 0 ? (
              <div className="space-y-4">
                <MessageList />
                <div className="flex flex-wrap gap-2">
                  {EXAMPLES.map((ex) => (
                    <button key={ex} className="btn !min-h-10 !py-2 text-[15px]" onClick={() => chat.send(ex)}>
                      {ex}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <MessageList />
            )}
          </Card>
          <Card className="mt-4">
            <Composer />
          </Card>
        </div>
      </div>
    </>
  );
}
