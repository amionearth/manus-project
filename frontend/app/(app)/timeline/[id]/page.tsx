"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { api } from "@/lib/api";
import { Badge, Card, ErrorNote, PageHeader, Spinner } from "@/components/ui";

type Detail = {
  event_id?: string;
  title?: string;
  summary?: string;
  occurred_at?: string;
  sources?: { source_id: string; modality: string; captured_at_local?: string; sha256?: string }[];
  people?: { person_id: string; display_name?: string; name?: string; status?: string }[];
  utterances?: { speaker_label?: string; person_id?: string; text: string; start_s?: number }[];
  assertions?: { text?: string; confidence?: number; source?: string }[];
  [key: string]: unknown;
};

export default function EventDetailPage() {
  const { id } = useParams<{ id: string }>();
  const detail = useQuery({
    queryKey: ["event", id],
    queryFn: () => api<Detail>(`/api/events/${id}`),
    enabled: Boolean(id),
  });
  const event = detail.data;
  const utterances = detail.data?.utterances ?? [];
  const nameFor = (personId?: string, fallback?: string) => {
    if (!personId) return fallback ?? "Speaker";
    const person = (detail.data?.people ?? []).find((p) => p.person_id === personId);
    return person?.display_name ?? person?.name ?? fallback ?? "Unknown speaker";
  };
  const when = (() => {
    if (!event?.occurred_at) return "Original evidence is shown below.";
    const d = new Date(event.occurred_at);
    if (Number.isNaN(d.getTime())) return event.occurred_at;
    return d.toLocaleString(undefined, {
      weekday: "long", day: "numeric", month: "long", year: "numeric",
      hour: "2-digit", minute: "2-digit",
    });
  })();

  return (
    <>
      <PageHeader title={event?.title ?? "Memory event"}
        subtitle={when}
        action={<Link href="/timeline" className="btn">Back to timeline</Link>} />
      {detail.isLoading ? <Spinner /> : null}
      {detail.error ? <ErrorNote error={detail.error} /> : null}
      {detail.data ? (
        <div className="grid gap-6 lg:grid-cols-[2fr_1fr]">
          <div className="space-y-6">
            <Card>
              <h2>What happened</h2>
              <p className="mt-2">{event?.summary ?? "No AI summary was stored for this event."}</p>
            </Card>
            <Card>
              <h2>Transcript</h2>
              {utterances.length === 0 ? <p className="muted mt-2">No transcript for this event.</p> : (
                <ol className="mt-3 space-y-3">
                  {utterances.map((u, i) => (
                    <li key={i} className="rounded-xl bg-paper p-3">
                      <p className="text-sm font-semibold text-teal">
                        {nameFor(u.person_id, u.speaker_label)} {u.start_s !== undefined ? `· ${u.start_s}s` : ""}
                      </p>
                      <p>{u.text}</p>
                    </li>
                  ))}
                </ol>
              )}
            </Card>
          </div>
          <div className="space-y-6">
            <Card>
              <h2>Evidence</h2>
              {(detail.data.sources ?? []).length === 0 ? <p className="muted mt-2">No files linked.</p> : (
                <ul className="mt-3 space-y-3">
                  {(detail.data.sources ?? []).map((s) => (
                    <li key={s.source_id} className="rounded-xl border border-line p-3">
                      <Badge>{s.modality}</Badge>
                      {s.modality === "photo" ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={`/api/media/${s.source_id}`} alt="Original capture" className="mt-3 w-full rounded-lg" />
                      ) : (
                        <audio controls className="mt-3 w-full" src={`/api/media/${s.source_id}`} />
                      )}
                      <p className="muted mt-2 break-all text-xs">SHA-256 {s.sha256?.slice(0, 16) ?? "not recorded"}…</p>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card>
              <h2>People</h2>
              {(detail.data.people ?? []).length === 0 ? <p className="muted mt-2">No people linked.</p> : (
                <ul className="mt-3 space-y-2">
                  {(detail.data.people ?? []).map((p) => (
                    <li key={p.person_id}>{p.display_name ?? p.name ?? "Unknown person"}</li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </div>
      ) : null}
    </>
  );
}
