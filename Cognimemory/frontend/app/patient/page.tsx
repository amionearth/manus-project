"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { BookHeart, CalendarClock, Heart, MessageCircle, Mic, Sparkles } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import {
  api,
  chatVoice,
  type ChatReply,
  type EventItem,
  type Task,
  type User,
} from "@/lib/api";
import { useLiveUpdates } from "@/components/live";

type Msg = { message_id: string; role: string; text: string; created_at: string };

function nice(iso?: string | null) {
  if (!iso) return "No time set";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export default function PatientPage() {
  useLiveUpdates();
  const [answer, setAnswer] = useState<ChatReply | null>(null);
  const [listening, setListening] = useState(false);
  const [note, setNote] = useState("");
  const recorderRef = useState<{ current: MediaRecorder | null }>(() => ({ current: null }))[0];

  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/api/auth/me"), retry: false });
  const tasks = useQuery({ queryKey: ["tasks"], queryFn: () => api<Task[]>("/api/tasks") });
  const events = useQuery({ queryKey: ["events"], queryFn: () => api<EventItem[]>("/api/events?limit=4") });
  const messages = useQuery({
    queryKey: ["messages"],
    queryFn: () => api<{ session_id: string; messages: Msg[] }>("/api/family/messages"),
    retry: false,
  });

  const voice = useMutation({
    mutationFn: (blob: Blob) => chatVoice(blob),
    onSuccess: (d) => {
      setAnswer(d);
      if (typeof window !== "undefined" && window.speechSynthesis) {
        window.speechSynthesis.cancel();
        const u = new SpeechSynthesisUtterance(d.reply);
        u.rate = 0.95;
        window.speechSynthesis.speak(u);
      }
    },
    onSettled: () => setListening(false),
  });

  const remember = useMutation({
    mutationFn: (text: string) => api("/api/note", { method: "POST", body: JSON.stringify({ question: text }) }),
    onSuccess: () => setNote(""),
  });

  async function startVoice() {
    if (listening) {
      recorderRef.current?.stop();
      return;
    }
    if (typeof window !== "undefined" && window.speechSynthesis) window.speechSynthesis.cancel();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      const chunks: Blob[] = [];
      mr.ondataavailable = (e) => {
        if (e.data.size) chunks.push(e.data);
      };
      mr.onstop = () => {
        stream.getTracks().forEach((t) => t.stop());
        voice.mutate(new Blob(chunks, { type: "audio/webm" }));
      };
      mr.start();
      recorderRef.current = mr;
      setListening(true);
    } catch {
      alert("The microphone is not available. Please allow microphone access, or use the Ask page.");
    }
  }

  const name = (me.data?.display_name || "friend").split(" ")[0];
  const now = Date.now();
  const upcoming = (tasks.data ?? [])
    .filter((t) => !["completed", "dismissed", "cancelled", "delivered"].includes(t.status))
    .sort((a, b) => (a.due_at_utc ?? "9999").localeCompare(b.due_at_utc ?? "9999"));
  const todays = upcoming.filter((t) => {
    const d = t.due_at_utc ? new Date(t.due_at_utc).getTime() : 0;
    return d && d - now < 36 * 3600 * 1000;
  });
  const appointments = upcoming.filter((t) => /appointment|doctor|clinic|function|visit/i.test(t.title)).slice(0, 3);
  const recent = (events.data ?? []).slice(0, 4);
  const lastMessages = [...(messages.data?.messages ?? [])].slice(-3).reverse();

  return (
    <main className="mx-auto min-h-screen max-w-5xl px-4 py-8">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <span className="grid h-14 w-14 place-items-center rounded-2xl bg-teal text-white"><Heart size={28} /></span>
          <div>
            <p className="text-3xl font-semibold">Hello, {name}</p>
            <p className="text-lg text-muted">{new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}</p>
          </div>
        </div>
        <Link href="/overview" className="btn">Caregiver view</Link>
      </header>

      <section className="mt-8 grid gap-4 md:grid-cols-2">
        <Link href="/ask" className="btn btn-primary btn-big !justify-start !p-7 text-left">
          <Sparkles size={32} /> Ask Cognimemory
        </Link>
        <button className="btn btn-big !justify-start !p-7 text-left" onClick={startVoice} disabled={voice.isPending}>
          <Mic size={32} /> {voice.isPending ? "Thinking…" : listening ? "Listening — press to stop" : "Voice conversation"}
        </button>
        <Link href="/timeline" className="btn btn-big !justify-start !p-7 text-left">
          <BookHeart size={32} /> My memories
        </Link>
        <Link href="/family" className="btn btn-big !justify-start !p-7 text-left">
          <MessageCircle size={32} /> Family messages
        </Link>
      </section>

      {voice.error ? <p className="card mt-4 border-[#efd9b4] bg-amber-soft text-[#7a4d0c]">{(voice.error as Error).message}</p> : null}
      {answer ? (
        <section className="card mt-4">
          {answer.transcript ? <p className="text-lg text-muted">You said: “{answer.transcript}”</p> : null}
          <p className="mt-2 text-2xl leading-relaxed">{answer.reply}</p>
        </section>
      ) : null}

      <div className="mt-6 grid gap-6 md:grid-cols-2">
        <section className="card">
          <h2 className="flex items-center gap-2 text-2xl"><CalendarClock size={24} className="text-teal" /> Today&apos;s reminders</h2>
          {todays.length === 0 ? (
            <p className="mt-2 text-lg text-muted">Nothing planned for today.</p>
          ) : (
            <ul className="mt-3 space-y-3">
              {todays.slice(0, 4).map((t) => (
                <li key={t.task_id} className="rounded-xl bg-teal-soft p-4 text-lg">
                  <p className="font-semibold">{t.title}</p>
                  <p className="text-muted">{nice(t.due_at_local)}</p>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card">
          <h2 className="text-2xl">Upcoming appointments</h2>
          {appointments.length === 0 ? (
            <p className="mt-2 text-lg text-muted">No appointments recorded.</p>
          ) : (
            <ul className="mt-3 space-y-3">
              {appointments.map((t) => (
                <li key={t.task_id} className="rounded-xl bg-paper p-4 text-lg">
                  <p className="font-semibold">{t.title}</p>
                  <p className="text-muted">{nice(t.due_at_local)}</p>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card">
          <h2 className="text-2xl">Recent memories</h2>
          {recent.length === 0 ? (
            <p className="mt-2 text-lg text-muted">No memories recorded yet.</p>
          ) : (
            <ul className="mt-3 space-y-3">
              {recent.map((e) => (
                <li key={e.event_id} className="rounded-xl bg-paper p-4">
                  <Link href={`/timeline/${e.event_id}`} className="text-lg font-semibold text-teal">
                    {e.title || "A recorded moment"}
                  </Link>
                  <p className="text-muted">{nice(e.occurred_at)}</p>
                  {e.summary ? <p className="mt-1 line-clamp-2">{e.summary}</p> : null}
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card">
          <h2 className="text-2xl">Family messages</h2>
          {lastMessages.length === 0 ? (
            <p className="mt-2 text-lg text-muted">No messages yet.</p>
          ) : (
            <ul className="mt-3 space-y-3">
              {lastMessages.map((m) => (
                <li key={m.message_id} className="rounded-xl bg-paper p-4">
                  <p className="text-[14px] uppercase tracking-wide text-muted">{m.role}</p>
                  <p className="text-lg">{m.text}</p>
                  <p className="text-[14px] text-muted">{nice(m.created_at)}</p>
                </li>
              ))}
            </ul>
          )}
          <Link href="/family" className="btn mt-4 w-full">Open messages</Link>
        </section>
      </div>

      <section className="card mt-6">
        <h2 className="text-2xl">Remember this for me</h2>
        <form className="mt-3 space-y-3" onSubmit={(e) => {
          e.preventDefault();
          if (note.trim()) remember.mutate(note.trim());
        }}>
          <textarea className="input min-h-[90px] text-lg" value={note} onChange={(e) => setNote(e.target.value)}
            placeholder="My glasses are on the kitchen table." />
          <button className="btn btn-big w-full" disabled={remember.isPending}>
            {remember.isPending ? "Saving…" : "Save this memory"}
          </button>
        </form>
        {remember.isSuccess ? <p className="mt-3 text-lg text-teal">Saved. I will remember that.</p> : null}
        {remember.error ? <p className="mt-3 text-[#7a4d0c]">{(remember.error as Error).message}</p> : null}
      </section>
    </main>
  );
}
