export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: "include",
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...init?.headers,
    },
    cache: "no-store",
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* keep status text */
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export type User = {
  user_id: string;
  username: string;
  role: string;
  display_name?: string;
  permissions?: string[];
};

export type Person = {
  person_id: string;
  display_name?: string | null;
  name?: string | null;
  relation?: string;
  status?: string;
  encounter_count?: number;
  last_seen_utc?: string | null;
  links?: unknown[];
  account?: {
    user_id: string;
    username: string;
    role: string;
    display_name?: string | null;
    disabled?: boolean;
  } | null;
};

export type EventItem = {
  event_id: string;
  title?: string;
  summary?: string;
  occurred_at?: string;
  people?: Person[] | number;
  sources?: { source_id: string; modality: string; sha256?: string }[] | number;
  utterance_count?: number;
};

export type Task = {
  task_id: string;
  title: string;
  description?: string;
  due_at_local?: string | null;
  due_at_utc?: string | null;
  timezone?: string;
  recurrence?: string | null;
  all_day?: number;
  status: string;
  source?: string;
  notes?: string;
  created_by?: string;
  created_by_name?: string;
  created_by_user?: string | null;
};

export type Message = {
  message_id: string;
  sender_id: string;
  sender_name?: string;
  body: string;
  created_at_local?: string;
  created_at_utc?: string;
};

export type Dashboard = {
  today_events?: EventItem[];
  people_today?: Person[] | number;
  upcoming_tasks?: Task[];
  recent_events?: EventItem[];
  unread_messages?: number;
  unknown_people?: Person[];
  [key: string]: unknown;
};

export type Answer = {
  answer: string;
  explanation?: string;
  abstained?: boolean;
  citations: { event_id?: string; source_id?: string; type?: string; id?: string }[];
  claims?: { text?: string; confidence?: number; kind?: string }[];
  confidence?: number;
};

type RawAnswer = {
  answer?: string;
  spoken_answer?: string;
  caregiver_answer?: string;
  explanation?: string;
  abstained?: boolean;
  citations?: { type?: string; id?: string; event_id?: string; source_id?: string }[];
  claims?: { text?: string; confidence?: number; kind?: string }[];
};

function normalizeAnswer(raw: RawAnswer): Answer {
  const confidence = raw.claims?.length
    ? Math.max(...raw.claims.map((c) => c.confidence ?? 0))
    : undefined;
  return {
    answer: raw.spoken_answer ?? raw.answer ?? (raw.abstained ? "I do not have that memory." : ""),
    explanation: raw.caregiver_answer ?? raw.explanation,
    abstained: raw.abstained,
    confidence,
    claims: raw.claims,
    citations: (raw.citations ?? []).map((c) => ({
      ...c,
      event_id: c.event_id ?? (c.type === "event" ? c.id : undefined),
      source_id: c.source_id ?? (c.type === "source" ? c.id : undefined),
    })),
  };
}

export async function askQuestion(question: string): Promise<Answer> {
  return normalizeAnswer(
    await api<RawAnswer>("/api/ask", { method: "POST", body: JSON.stringify({ question }) }),
  );
}

export async function askVoice(blob: Blob): Promise<Answer> {
  const form = new FormData();
  form.append("file", blob, "question.webm");
  return normalizeAnswer(await api<RawAnswer>("/api/ask/voice", { method: "POST", body: form }));
}

export type Citation = { kind: string; id: string; label: string; when?: string };
export type ChatMessage = {
  message_id: string;
  role: "user" | "assistant" | "tool";
  text: string;
  citations: Citation[];
  tool_calls?: ToolCall[];
  created_at: string;
};
export type ToolCall = { name: string; arguments?: Record<string, unknown>; result?: unknown; error?: string };
export type ChatReply = {
  session_id: string;
  reply: string;
  message_id: string;
  citations: Citation[];
  llm_model: string;
  llm_error: string | null;
  used_memories: number;
  latency_ms: number;
  tool_calls?: ToolCall[];
  task?: Task | null;
  pending?: { kind: string; question: string } | null;
  transcript?: string;
  stt_model?: string;
};
export type ChatSession = {
  session_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
  last_message?: string;
  pending?: { kind: string; question: string } | null;
};
export function chatSend(text: string, sessionId?: string | null, page?: string | null): Promise<ChatReply> {
  return api<ChatReply>("/api/chat", {
    method: "POST",
    body: JSON.stringify({ text, session_id: sessionId ?? null, page: page ?? null }),
  });
}
export function chatSessions(): Promise<{ sessions: ChatSession[] }> {
  return api("/api/chat/sessions");
}
export function chatNewSession(): Promise<ChatSession> {
  return api("/api/chat/sessions", { method: "POST" });
}
export function chatRename(sessionId: string, title: string): Promise<ChatSession> {
  return api(`/api/chat/sessions/${sessionId}`, { method: "PATCH", body: JSON.stringify({ title }) });
}
export function chatDelete(sessionId: string): Promise<{ ok: boolean }> {
  return api(`/api/chat/sessions/${sessionId}`, { method: "DELETE" });
}
export type NotificationItem = {
  delivery_id: string;
  task_id: string;
  title: string;
  due_at_local?: string;
  all_day?: number;
  delivered_at: string;
  status: string;
};
export function notifications(): Promise<{ notifications: NotificationItem[] }> {
  return api("/api/notifications");
}
export function chatVoice(blob: Blob, sessionId?: string | null): Promise<ChatReply> {
  const form = new FormData();
  form.append("file", blob, "question.webm");
  if (sessionId) form.append("session_id", sessionId);
  return api<ChatReply>("/api/chat/voice", { method: "POST", body: form });
}
export function chatHistory(
  sessionId: string,
): Promise<{ session_id: string; messages: ChatMessage[]; session?: ChatSession | null }> {
  return api(`/api/chat/${sessionId}`);
}
export function chatClear(sessionId: string): Promise<{ ok: boolean }> {
  return api(`/api/chat/${sessionId}/clear`, { method: "POST" });
}
export function llmStatus(): Promise<{ available: boolean; model: string; installed: string[] }> {
  return api("/api/llm/status");
}

export function formatWhen(value?: string | null, opts: { withTime?: boolean } = {}): string {
  if (!value) return "Time not recorded";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  const date = d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
  if (opts.withTime === false) return date;
  const time = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return `${date}, ${time}`;
}
