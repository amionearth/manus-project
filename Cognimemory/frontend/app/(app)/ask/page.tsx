"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Bot, Mic, Send, Square, Volume2, VolumeX, Trash2, User } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import {
  chatClear,
  chatSend,
  chatVoice,
  llmStatus,
  type ChatMessage,
  type Citation,
} from "@/lib/api";
import { Badge, Card, PageHeader } from "@/components/ui";

const EXAMPLES = [
  "What did Anu bring when she visited?",
  "Who is Rahul?",
  "What did Rahul tell me on the phone?",
  "Where did I keep my glasses?",
];

type Msg = ChatMessage & { pending?: boolean };

function fmt(iso: string) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export default function AskPage() {
  const [messages, setMessages] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [session, setSession] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [speak, setSpeak] = useState(true);
  const [status, setStatus] = useState<"idle" | "listening" | "thinking" | "speaking">("idle");
  const recorder = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);
  const bottom = useRef<HTMLDivElement | null>(null);

  const llm = useQuery({ queryKey: ["llm"], queryFn: llmStatus, staleTime: 60_000 });

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, status]);

  function say(reply: string) {
    if (!speak || typeof window === "undefined" || !window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(reply);
    utter.rate = 0.95;
    utter.onstart = () => setStatus("speaking");
    utter.onend = () => setStatus("idle");
    utter.onerror = () => setStatus("idle");
    window.speechSynthesis.speak(utter);
  }

  function stopSpeaking() {
    window.speechSynthesis?.cancel();
    setStatus("idle");
  }

  function appendUser(body: string) {
    const now = new Date().toISOString();
    setMessages((m) => [
      ...m,
      { message_id: `local-${Date.now()}`, role: "user", text: body, citations: [], created_at: now },
      { message_id: `pending-${Date.now()}`, role: "assistant", text: "", citations: [], created_at: now, pending: true },
    ]);
  }

  function appendAssistant(reply: string, citations: Citation[]) {
    setMessages((m) => {
      const copy = [...m];
      const idx = copy.findIndex((x) => x.pending);
      const msg: Msg = {
        message_id: `a-${Date.now()}`,
        role: "assistant",
        text: reply,
        citations,
        created_at: new Date().toISOString(),
      };
      if (idx >= 0) copy[idx] = msg;
      else copy.push(msg);
      return copy;
    });
  }

  function appendError(message: string) {
    setMessages((m) => {
      const copy = [...m];
      const idx = copy.findIndex((x) => x.pending);
      const msg: Msg = {
        message_id: `e-${Date.now()}`,
        role: "assistant",
        text: message,
        citations: [],
        created_at: new Date().toISOString(),
      };
      if (idx >= 0) copy[idx] = msg;
      else copy.push(msg);
      return copy;
    });
  }

  const sendText = useMutation({
    mutationFn: (q: string) => chatSend(q, session),
    onMutate: () => setStatus("thinking"),
    onSuccess: (d) => {
      setSession(d.session_id);
      appendAssistant(d.reply, d.citations ?? []);
      say(d.reply);
      if (status !== "speaking") setStatus("idle");
    },
    onError: (e: Error) => {
      appendError(`Sorry, something went wrong: ${e.message}`);
      setStatus("idle");
    },
  });

  const sendVoice = useMutation({
    mutationFn: (blob: Blob) => chatVoice(blob, session),
    onMutate: () => setStatus("thinking"),
    onSuccess: (d) => {
      setSession(d.session_id);
      if (d.transcript) {
        setMessages((m) => {
          const copy = [...m];
          const userIdx = [...copy].reverse().findIndex((x) => x.role === "user" && x.text.startsWith("🎤"));
          const idx = userIdx >= 0 ? copy.length - 1 - userIdx : -1;
          if (idx >= 0) copy[idx] = { ...copy[idx], text: d.transcript as string };
          return copy;
        });
      }
      appendAssistant(d.reply, d.citations ?? []);
      say(d.reply);
      if (status !== "speaking") setStatus("idle");
    },
    onError: (e: Error) => {
      appendError(`I could not hear that: ${e.message}`);
      setStatus("idle");
    },
  });

  const clear = useMutation({
    mutationFn: () => chatClear(session as string),
    onSuccess: () => setMessages([]),
  });

  function submit() {
    const q = text.trim();
    if (!q || sendText.isPending || sendVoice.isPending) return;
    setText("");
    appendUser(q);
    sendText.mutate(q);
  }

  async function toggleRecording() {
    if (recording) {
      recorder.current?.stop();
      setRecording(false);
      return;
    }
    stopSpeaking();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      chunks.current = [];
      mr.ondataavailable = (e) => {
        if (e.data.size) chunks.current.push(e.data);
      };
      mr.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        appendUser("🎤 …");
        sendVoice.mutate(new Blob(chunks.current, { type: "audio/webm" }));
      };
      mr.start();
      recorder.current = mr;
      setRecording(true);
      setStatus("listening");
    } catch {
      alert("The microphone is not available. Please allow microphone access, or type your question.");
    }
  }

  const busy = sendText.isPending || sendVoice.isPending;

  return (
    <>
      <PageHeader
        title="Ask Cognimemory"
        subtitle="A conversation, not a search box. Answers use only the memories stored on this computer, and say so when something was never recorded."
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
          {llm.data && !llm.data.available ? (
            <span className="muted">Start Ollama to get full conversational answers.</span>
          ) : null}
        </div>
        <div className="flex items-center gap-2">
          <button className="btn !min-h-10 !py-2" onClick={() => { if (speak) stopSpeaking(); setSpeak(!speak); }}>
            {speak ? <Volume2 size={18} /> : <VolumeX size={18} />} {speak ? "Voice on" : "Voice off"}
          </button>
          {messages.length ? (
            <button className="btn !min-h-10 !py-2" onClick={() => clear.mutate()} disabled={!session}>
              <Trash2 size={18} /> New conversation
            </button>
          ) : null}
        </div>
      </Card>

      <Card className="min-h-[380px]">
        {messages.length === 0 ? (
          <div className="space-y-4">
            <p className="text-xl">Hello. What would you like to remember?</p>
            <p className="muted">You can type, or press the microphone and simply talk.</p>
            <div className="flex flex-wrap gap-2">
              {EXAMPLES.map((ex) => (
                <button
                  key={ex}
                  className="btn !min-h-10 !py-2 text-[15px]"
                  onClick={() => {
                    appendUser(ex);
                    sendText.mutate(ex);
                  }}
                >
                  {ex}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <ul className="space-y-4">
            {messages.map((m) => (
              <li key={m.message_id} className={`flex gap-3 ${m.role === "user" ? "justify-end" : ""}`}>
                {m.role === "assistant" ? (
                  <span className="mt-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-teal/10 text-teal">
                    <Bot size={20} />
                  </span>
                ) : null}
                <div
                  className={`max-w-[78%] rounded-2xl px-4 py-3 ${
                    m.role === "user" ? "bg-teal text-white" : "bg-paper"
                  }`}
                >
                  {m.pending ? (
                    <span className="inline-flex items-center gap-2 text-[15px]">
                      <span className="h-2 w-2 animate-pulse rounded-full bg-teal" /> Looking through your memories…
                    </span>
                  ) : (
                    <>
                      <p className="whitespace-pre-wrap text-lg leading-relaxed">{m.text}</p>
                      {m.citations?.length ? (
                        <div className="mt-3 flex flex-wrap gap-2">
                          {m.citations.map((c, i) =>
                            c.kind === "event" && c.id ? (
                              <Link key={`${c.id}-${i}`} href={`/timeline/${c.id}`} className="badge">
                                {c.label || "Open memory"}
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
                      {m.role === "assistant" ? (
                        <div className="mt-2 flex gap-3 text-[13px] text-ink/50">
                          <button onClick={() => say(m.text)} className="inline-flex items-center gap-1 hover:text-teal">
                            <Volume2 size={14} /> Repeat
                          </button>
                          <span>{fmt(m.created_at)}</span>
                        </div>
                      ) : null}
                    </>
                  )}
                </div>
                {m.role === "user" ? (
                  <span className="mt-1 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-ink/10">
                    <User size={18} />
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        <div ref={bottom} />
      </Card>

      <Card className="mt-4">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
          className="flex flex-wrap items-end gap-3"
        >
          <label className="min-w-[240px] flex-1">
            <span className="sr-only">Your message</span>
            <textarea
              className="input min-h-[64px] py-3"
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  submit();
                }
              }}
              placeholder="Type your question, or press the microphone…"
            />
          </label>
          <button type="submit" className="btn btn-primary btn-big" disabled={busy || !text.trim()}>
            <Send size={20} /> Send
          </button>
          <button
            type="button"
            onClick={toggleRecording}
            disabled={sendVoice.isPending}
            className={`btn btn-big ${recording ? "!bg-coral !text-white" : ""}`}
            aria-label={recording ? "Stop recording" : "Start recording"}
          >
            {recording ? <Square size={20} /> : <Mic size={20} />}
            {recording ? "Stop" : "Speak"}
          </button>
          {status === "speaking" ? (
            <button type="button" className="btn btn-big" onClick={stopSpeaking}>
              <VolumeX size={20} /> Stop speaking
            </button>
          ) : null}
        </form>
        <p className="muted mt-3 text-[14px]">
          {status === "listening"
            ? "Listening… press Stop when you finish speaking."
            : status === "thinking"
              ? "Thinking… the local model is reading your memories."
              : status === "speaking"
                ? "Speaking. Press Stop speaking to interrupt."
                : "Ready."}
        </p>
      </Card>
    </>
  );
}
