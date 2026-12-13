"use client";

import { Bot, CalendarCheck, MessageCircle, Mic, Send, Square, Volume2, VolumeX, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useChat } from "@/components/chat-provider";
import { usePathname } from "next/navigation";

function fmt(iso: string) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

const TOOL_LABELS: Record<string, string> = {
  create_reminder: "Reminder saved",
  update_reminder: "Reminder updated",
  delete_reminder: "Reminder cancelled",
  complete_reminder: "Reminder completed",
  snooze_reminder: "Reminder snoozed",
  list_reminders: "Reminders checked",
  get_reminder: "Reminder opened",
};

export function MessageList({ compact = false }: { compact?: boolean }) {
  const { messages, sending } = useChat();
  const bottom = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, sending]);

  if (messages.length === 0) {
    return (
      <div className="space-y-2">
        <p className="text-xl">Hello. What would you like to remember?</p>
        <p className="muted">Ask about your day, or say “remind me to …”.</p>
      </div>
    );
  }

  return (
    <>
      <ul className="space-y-4">
        {messages.map((m) => (
          <li key={m.message_id} className={`flex gap-3 ${m.role === "user" ? "justify-end" : ""}`}>
            {m.role === "assistant" ? (
              <span className="mt-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-teal/10 text-teal">
                <Bot size={20} />
              </span>
            ) : null}
            <div
              className={`max-w-[85%] rounded-2xl px-4 py-3 ${
                m.role === "user" ? "bg-teal text-white" : "bg-paper"
              }`}
            >
              {m.pending ? (
                <span className="inline-flex items-center gap-2 text-[15px]">
                  <span className="h-2 w-2 animate-pulse rounded-full bg-teal" /> Working on it…
                </span>
              ) : (
                <>
                  <p className={`whitespace-pre-wrap leading-relaxed ${compact ? "text-[16px]" : "text-lg"}`}>
                    {m.text}
                  </p>
                  {m.tool_calls?.length ? (
                    <div className="mt-2 flex flex-wrap gap-2">
                      {m.tool_calls.map((t, i) => (
                        <span
                          key={`${t.name}-${i}`}
                          className="inline-flex items-center gap-1 rounded-full bg-teal/10 px-2 py-1 text-[12px] text-teal"
                        >
                          <CalendarCheck size={13} /> {TOOL_LABELS[t.name] ?? t.name}
                        </span>
                      ))}
                    </div>
                  ) : null}
                  {m.citations?.length ? (
                    <div className="mt-3 flex flex-wrap gap-2">
                      {m.citations.map((c, i) =>
                        c.kind === "event" && c.id ? (
                          <Link key={`${c.id}-${i}`} href={`/timeline/${c.id}`} className="badge">
                            {c.label || "Open memory"}
                            {c.when ? ` · ${c.when}` : ""}
                          </Link>
                        ) : c.kind === "task" ? (
                          <Link key={`${c.id}-${i}`} href="/tasks" className="badge">
                            {c.label || "Reminder"}
                            {c.when ? ` · ${c.when}` : ""}
                          </Link>
                        ) : (
                          <span key={`${c.id}-${i}`} className="badge">
                            {c.label || c.kind}
                          </span>
                        ),
                      )}
                    </div>
                  ) : null}
                  {m.role === "assistant" ? <p className="mt-2 text-[12px] text-ink/40">{fmt(m.created_at)}</p> : null}
                </>
              )}
            </div>
          </li>
        ))}
      </ul>
      <div ref={bottom} />
    </>
  );
}

export function Composer({ compact = false }: { compact?: boolean }) {
  const { send, sendVoice, sending, status, setStatus } = useChat();
  const [text, setText] = useState("");
  const [recording, setRecording] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);

  function submit() {
    const q = text.trim();
    if (!q || sending) return;
    setText("");
    void send(q);
  }

  async function toggleRecording() {
    if (recording) {
      recorder.current?.stop();
      setRecording(false);
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      chunks.current = [];
      mr.ondataavailable = (e) => {
        if (e.data.size) chunks.current.push(e.data);
      };
      mr.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        void sendVoice(new Blob(chunks.current, { type: "audio/webm" }));
      };
      mr.start();
      recorder.current = mr;
      setRecording(true);
      setStatus("listening");
    } catch {
      alert("The microphone is not available. Please allow microphone access, or type your question.");
    }
  }

  return (
    <div>
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <label className="min-w-[200px] flex-1">
          <span className="sr-only">Your message</span>
          <textarea
            className={`input ${compact ? "min-h-[52px]" : "min-h-[64px]"} py-3`}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
            placeholder={compact ? "Ask or say “remind me to…”" : "Type your question, or press the microphone…"}
          />
        </label>
        <button type="submit" className={`btn btn-primary ${compact ? "" : "btn-big"}`} disabled={sending || !text.trim()}>
          <Send size={18} /> Send
        </button>
        <button
          type="button"
          onClick={toggleRecording}
          disabled={sending}
          className={`btn ${compact ? "" : "btn-big"} ${recording ? "!bg-coral !text-white" : ""}`}
          aria-label={recording ? "Stop recording" : "Start recording"}
        >
          {recording ? <Square size={18} /> : <Mic size={18} />}
          {recording ? "Stop" : "Speak"}
        </button>
        {status === "speaking" ? (
          <button type="button" className="btn" onClick={() => { window.speechSynthesis?.cancel(); setStatus("idle"); }}>
            <VolumeX size={18} /> Stop
          </button>
        ) : null}
      </form>
      <p className="muted mt-2 text-[13px]">
        {status === "listening"
          ? "Listening… press Stop when you finish speaking."
          : status === "thinking"
            ? "Thinking…"
            : status === "speaking"
              ? "Speaking. Press Stop to interrupt."
              : "Ready."}
      </p>
    </div>
  );
}

export function AssistantDock() {
  const { messages, send, pending, speak, setSpeak } = useChat();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const pathname = usePathname();
  const onAskPage = pathname?.startsWith("/ask");

  if (onAskPage) return null;

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="fixed bottom-6 right-6 z-40 flex h-14 w-14 items-center justify-center rounded-full bg-teal text-white shadow-lg"
        aria-label="Open the assistant"
        title="Ask Cognimemory"
      >
        {open ? <X size={24} /> : <MessageCircle size={26} />}
        {!open && pending ? (
          <span className="absolute -right-0.5 -top-0.5 h-4 w-4 rounded-full border-2 border-white bg-amber-500" />
        ) : null}
      </button>
      {open ? (
        <section className="fixed bottom-24 right-6 z-40 flex h-[560px] w-[380px] max-w-[92vw] flex-col rounded-2xl border border-line bg-white shadow-2xl">
          <header className="flex items-center justify-between border-b border-line px-4 py-3">
            <div>
              <p className="font-semibold">Cognimemory assistant</p>
              <p className="muted text-[13px]">
                {pending ? pending.question : "Your conversation follows you around the app."}
              </p>
            </div>
            <button
              className="btn !min-h-9 !px-2"
              onClick={() => setSpeak(!speak)}
              aria-label={speak ? "Turn voice off" : "Turn voice on"}
            >
              {speak ? <Volume2 size={16} /> : <VolumeX size={16} />}
            </button>
          </header>
          <div className="flex-1 overflow-y-auto px-4 py-4">
            <MessageList compact />
          </div>
          <form
            className="flex items-center gap-2 border-t border-line p-3"
            onSubmit={(e) => {
              e.preventDefault();
              const q = text.trim();
              if (!q) return;
              setText("");
              void send(q);
            }}
          >
            <input
              className="input flex-1"
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={pending ? "Answer the question…" : "Ask something…"}
            />
            <button className="btn btn-primary !px-3" type="submit" aria-label="Send">
              <Send size={18} />
            </button>
          </form>
        </section>
      ) : null}
    </>
  );
}
