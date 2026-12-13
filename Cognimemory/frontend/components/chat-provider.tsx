"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  chatDelete,
  chatHistory,
  chatNewSession,
  chatRename,
  chatSend,
  chatSessions,
  chatVoice,
  type ChatMessage,
  type ChatSession,
  type Citation,
  type ToolCall,
} from "@/lib/api";

export type Msg = ChatMessage & { pending?: boolean };

type ChatState = {
  sessionId: string | null;
  messages: Msg[];
  sessions: ChatSession[];
  sending: boolean;
  loading: boolean;
  pending: { kind: string; question: string } | null;
  speak: boolean;
  setSpeak: (on: boolean) => void;
  send: (text: string) => Promise<void>;
  sendVoice: (blob: Blob) => Promise<void>;
  newConversation: () => Promise<void>;
  openConversation: (id: string) => Promise<void>;
  renameConversation: (id: string, title: string) => Promise<void>;
  deleteConversation: (id: string) => Promise<void>;
  refreshSessions: () => Promise<void>;
  status: "idle" | "listening" | "thinking" | "speaking";
  setStatus: (s: "idle" | "listening" | "thinking" | "speaking") => void;
};

const ChatContext = createContext<ChatState | null>(null);
const SESSION_KEY = "cm_chat_session";
const SPEAK_KEY = "cm_chat_speak";

export function ChatProvider({ children }: { children: React.ReactNode }) {
  const qc = useQueryClient();
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [sending, setSending] = useState(false);
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState<{ kind: string; question: string } | null>(null);
  const [speak, setSpeakState] = useState(true);
  const [status, setStatus] = useState<ChatState["status"]>("idle");
  const speakRef = useRef(true);
  const sessionRef = useRef<string | null>(null);

  useEffect(() => {
    speakRef.current = speak;
  }, [speak]);
  useEffect(() => {
    sessionRef.current = sessionId;
  }, [sessionId]);

  const refreshSessions = useCallback(async () => {
    try {
      const data = await chatSessions();
      setSessions(data.sessions);
    } catch {
      /* signed-out or offline: the list simply stays as it is */
    }
  }, []);

  const load = useCallback(async (id: string | null) => {
    if (!id) {
      setMessages([]);
      setPending(null);
      return;
    }
    try {
      const data = await chatHistory(id);
      setMessages(data.messages.filter((m) => m.role !== "tool"));
      setPending(data.session?.pending ?? null);
    } catch {
      setMessages([]);
    }
  }, []);

  useEffect(() => {
    const stored = typeof window !== "undefined" ? window.localStorage.getItem(SESSION_KEY) : null;
    const speakStored = typeof window !== "undefined" ? window.localStorage.getItem(SPEAK_KEY) : null;
    if (speakStored === "0") setSpeakState(false);
    setSessionId(stored);
    Promise.all([load(stored), refreshSessions()]).finally(() => setLoading(false));
  }, [load, refreshSessions]);

  const remember = useCallback((id: string) => {
    setSessionId(id);
    if (typeof window !== "undefined") window.localStorage.setItem(SESSION_KEY, id);
  }, []);

  const say = useCallback((text: string) => {
    if (!speakRef.current || typeof window === "undefined" || !window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.rate = 0.95;
    utter.onstart = () => setStatus("speaking");
    utter.onend = () => setStatus("idle");
    utter.onerror = () => setStatus("idle");
    window.speechSynthesis.speak(utter);
  }, []);

  const appendUser = useCallback((text: string) => {
    const now = new Date().toISOString();
    setMessages((m) => [
      ...m,
      { message_id: `local-${Date.now()}`, role: "user", text, citations: [], created_at: now },
      { message_id: `pending-${Date.now()}`, role: "assistant", text: "", citations: [], created_at: now, pending: true },
    ]);
  }, []);

  const finish = useCallback(
    (reply: string, citations: Citation[], toolCalls: ToolCall[]) => {
      setMessages((m) => {
        const copy = [...m];
        const idx = copy.findIndex((x) => x.pending);
        const msg: Msg = {
          message_id: `a-${Date.now()}`,
          role: "assistant",
          text: reply,
          citations,
          tool_calls: toolCalls,
          created_at: new Date().toISOString(),
        };
        if (idx >= 0) copy[idx] = msg;
        else copy.push(msg);
        return copy;
      });
    },
    [],
  );

  const fail = useCallback((message: string) => {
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
  }, []);

  const pageName = useCallback(() => {
    if (typeof window === "undefined") return null;
    const seg = window.location.pathname.split("/").filter(Boolean)[0] ?? "overview";
    return seg;
  }, []);

  const send = useCallback(
    async (text: string) => {
      const q = text.trim();
      if (!q || sending) return;
      appendUser(q);
      setSending(true);
      setStatus("thinking");
      try {
        const d = await chatSend(q, sessionRef.current, pageName());
        remember(d.session_id);
        finish(d.reply, d.citations ?? [], d.tool_calls ?? []);
        setPending(d.pending ?? null);
        if (d.task) qc.invalidateQueries({ queryKey: ["tasks"] });
        say(d.reply);
        void refreshSessions();
      } catch (e) {
        fail(`Sorry, something went wrong: ${(e as Error).message}`);
        setStatus("idle");
      } finally {
        setSending(false);
        setStatus((s) => (s === "speaking" ? s : "idle"));
      }
    },
    [appendUser, finish, fail, pageName, qc, refreshSessions, remember, say, sending],
  );

  const sendVoice = useCallback(
    async (blob: Blob) => {
      if (sending) return;
      appendUser("🎤 …");
      setSending(true);
      setStatus("thinking");
      try {
        const d = await chatVoice(blob, sessionRef.current);
        remember(d.session_id);
        if (d.transcript) {
          setMessages((m) => {
            const copy = [...m];
            const idx = copy.map((x) => x.text).lastIndexOf("🎤 …");
            if (idx >= 0) copy[idx] = { ...copy[idx], text: d.transcript as string };
            return copy;
          });
        }
        finish(d.reply, d.citations ?? [], d.tool_calls ?? []);
        setPending(d.pending ?? null);
        if (d.task) qc.invalidateQueries({ queryKey: ["tasks"] });
        say(d.reply);
        void refreshSessions();
      } catch (e) {
        fail(`I could not hear that: ${(e as Error).message}`);
        setStatus("idle");
      } finally {
        setSending(false);
        setStatus((s) => (s === "speaking" ? s : "idle"));
      }
    },
    [appendUser, finish, fail, qc, refreshSessions, remember, say, sending],
  );

  const newConversation = useCallback(async () => {
    try {
      const s = await chatNewSession();
      remember(s.session_id);
      setMessages([]);
      setPending(null);
      void refreshSessions();
    } catch {
      /* offline: keep the current conversation rather than pretending */
    }
  }, [refreshSessions, remember]);

  const openConversation = useCallback(
    async (id: string) => {
      remember(id);
      setLoading(true);
      await load(id);
      setLoading(false);
    },
    [load, remember],
  );

  const renameConversation = useCallback(
    async (id: string, title: string) => {
      try {
        await chatRename(id, title);
        void refreshSessions();
      } catch {
        /* ignore */
      }
    },
    [refreshSessions],
  );

  const deleteConversation = useCallback(
    async (id: string) => {
      try {
        await chatDelete(id);
      } catch {
        return;
      }
      if (sessionRef.current === id) {
        setSessionId(null);
        setMessages([]);
        setPending(null);
        if (typeof window !== "undefined") window.localStorage.removeItem(SESSION_KEY);
      }
      void refreshSessions();
    },
    [refreshSessions],
  );

  const setSpeak = useCallback((on: boolean) => {
    setSpeakState(on);
    if (typeof window !== "undefined") window.localStorage.setItem(SPEAK_KEY, on ? "1" : "0");
    if (!on) window.speechSynthesis?.cancel();
  }, []);

  const value = useMemo<ChatState>(
    () => ({
      sessionId,
      messages,
      sessions,
      sending,
      loading,
      pending,
      speak,
      setSpeak,
      send,
      sendVoice,
      newConversation,
      openConversation,
      renameConversation,
      deleteConversation,
      refreshSessions,
      status,
      setStatus,
    }),
    [sessionId, messages, sessions, sending, loading, pending, speak, setSpeak, send, sendVoice,
      newConversation, openConversation, renameConversation, deleteConversation, refreshSessions, status],
  );

  return <ChatContext.Provider value={value}>{children}</ChatContext.Provider>;
}

export function useChat(): ChatState {
  const ctx = useContext(ChatContext);
  if (!ctx) throw new Error("useChat must be used inside ChatProvider");
  return ctx;
}
