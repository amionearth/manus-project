"use client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Mic2, Users } from "lucide-react";
import { useState } from "react";
import { api, formatWhen, type Person } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

type Source = { source_id: string; modality: string; captured_at?: string; sha256?: string };

type Speaker = {
  speaker_key: string;
  display_label: string;
  status: string;
  person_id: string | null;
  confidence: number;
  utterances: number;
  first_s: number | null;
  last_s: number | null;
  corrected: boolean;
};

type Utterance = {
  utterance_id: string;
  speaker_key: string;
  display_label: string;
  speaker_status: string;
  text: string;
  start_s: number | null;
  end_s: number | null;
};

type ReviewSource = {
  source_id: string;
  captured_at: string;
  utterance_count: number;
  speaker_count: number;
  unidentified_count: number;
  speakers_detail: Speaker[];
  utterances: Utterance[];
};

function seconds(value: number | null | undefined) {
  if (value === null || value === undefined) return "";
  const total = Math.round(value);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function statusTone(status: string): "amber" | "muted" | undefined {
  if (status === "identified") return undefined;
  if (status === "uncertain") return "amber";
  return "muted";
}

function SpeakerLabeler({ source, people }: { source: ReviewSource; people: Person[] }) {
  const qc = useQueryClient();
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [done, setDone] = useState<string[]>([]);

  const label = useMutation({
    mutationFn: ({ speakerKey, personId, name }: { speakerKey: string; personId?: string; name?: string }) =>
      api<{ voice_module: { renamed: boolean; detail: string } }>(`/api/voice/review/${source.source_id}/label`, {
        method: "POST",
        body: JSON.stringify({ speaker_key: speakerKey, person_id: personId ?? null, name: name ?? null }),
      }),
    onSuccess: (_data, vars) => {
      setDone((prev) => [...prev, vars.speakerKey]);
      qc.invalidateQueries({ queryKey: ["voice-review"] });
      qc.invalidateQueries({ queryKey: ["people"] });
    },
  });

  if (source.speakers_detail.length === 0) {
    return <p className="muted text-sm">No speaker information for this recording.</p>;
  }

  return (
    <div className="space-y-3">
      {source.speakers_detail.map((speaker) => {
        const value = choice[speaker.speaker_key] ?? speaker.person_id ?? "";
        const isDone = done.includes(speaker.speaker_key);
        return (
          <div key={speaker.speaker_key || "none"} className="rounded-xl border border-line p-3">
            <div className="flex flex-wrap items-center gap-2">
              <p className="font-semibold">{speaker.display_label || "Unnamed speaker"}</p>
              <Badge tone={statusTone(speaker.status)}>{speaker.status}</Badge>
              <span className="muted text-sm">
                {speaker.utterances} turn(s), {seconds(speaker.first_s)}–{seconds(speaker.last_s)}
                {speaker.confidence ? ` · match ${Math.round(speaker.confidence * 100)}%` : ""}
              </span>
              {speaker.corrected ? <span className="text-sm text-teal">corrected by a caregiver</span> : null}
              {isDone ? <Check size={16} className="text-teal" /> : null}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <select
                className="input !min-h-10 max-w-[16rem] flex-1"
                value={value}
                onChange={(e) => setChoice((prev) => ({ ...prev, [speaker.speaker_key]: e.target.value }))}
                aria-label={`Who is ${speaker.display_label || "this speaker"}?`}
              >
                <option value="">Who is this?</option>
                {people.map((p) => (
                  <option key={p.person_id} value={p.person_id}>
                    {p.display_name ?? p.name ?? "Unnamed person"}
                  </option>
                ))}
              </select>
              <button
                className="btn !min-h-10 !py-2"
                disabled={!value || label.isPending}
                onClick={() => {
                  const person = people.find((p) => p.person_id === value);
                  label.mutate({
                    speakerKey: speaker.speaker_key,
                    personId: value,
                    name: person?.display_name ?? person?.name ?? undefined,
                  });
                }}
              >
                Save this speaker
              </button>
            </div>
          </div>
        );
      })}
      {label.error ? <ErrorNote error={label.error} /> : null}
      {label.isSuccess ? (
        <p className="muted text-sm">
          Saved. {label.data.voice_module.renamed ? "The voice model learned this name." : label.data.voice_module.detail}
        </p>
      ) : null}
    </div>
  );
}

export default function AudioPage() {
  const sources = useQuery({ queryKey: ["sources"], queryFn: () => api<Source[]>("/api/sources") });
  const review = useQuery({ queryKey: ["voice-review"], queryFn: () => api<ReviewSource[]>("/api/voice/review") });
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/people") });

  const audio = (sources.data ?? []).filter((s) => s.modality === "audio");
  const transcripts = review.data ?? [];
  const reviewed = new Set(transcripts.map((t) => t.source_id));

  return (
    <>
      <PageHeader
        title="Audio & Voice Review"
        subtitle="Original recordings, the transcript of each conversation, and who said what. Speaker names appear only after a caregiver confirms them."
      />
      {sources.isLoading || review.isLoading ? <Spinner /> : null}
      {sources.error ? <ErrorNote error={sources.error} /> : null}
      {review.error ? <ErrorNote error={review.error} /> : null}

      <div className="space-y-6">
        {transcripts.map((item) => (
          <Card key={item.source_id}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="flex items-center gap-2 font-medium">
                <Mic2 size={18} /> {formatWhen(item.captured_at, { withTime: true })}
              </p>
              <div className="flex items-center gap-2">
                <Badge tone={item.unidentified_count > 0 ? "amber" : "muted"}>
                  {item.speaker_count} speaker(s)
                  {item.unidentified_count > 0 ? `, ${item.unidentified_count} unnamed` : ""}
                </Badge>
                <a className="btn !min-h-9 !py-1 text-sm" href={`/api/media/${item.source_id}`} target="_blank" rel="noreferrer">
                  Open recording
                </a>
              </div>
            </div>
            <audio controls preload="none" className="mt-3 w-full" src={`/api/media/${item.source_id}`} />

            <div className="mt-4 grid gap-4 lg:grid-cols-2">
              <div>
                <h3 className="flex items-center gap-2 text-lg font-semibold">
                  <Users size={18} className="text-teal" /> Transcript
                </h3>
                <ol className="mt-2 space-y-2">
                  {item.utterances.map((utt) => (
                    <li key={utt.utterance_id} className="rounded-lg bg-paper px-3 py-2">
                      <p className="text-[13px] font-semibold uppercase tracking-wide text-teal">
                        {utt.display_label || "Unnamed speaker"} · {seconds(utt.start_s)}
                      </p>
                      <p>{utt.text}</p>
                    </li>
                  ))}
                </ol>
              </div>
              <div>
                <h3 className="text-lg font-semibold">Who is speaking?</h3>
                <p className="muted mb-2 text-sm">
                  Choose the right person for each voice. Corrections are saved to the database and reused.
                </p>
                <SpeakerLabeler source={item} people={people.data ?? []} />
              </div>
            </div>
          </Card>
        ))}

        {audio.filter((s) => !reviewed.has(s.source_id)).map((item) => (
          <Card key={item.source_id}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="flex items-center gap-2 font-medium">
                <Mic2 size={18} /> {formatWhen(item.captured_at, { withTime: true })}
              </p>
              <Badge tone="muted">Not transcribed yet</Badge>
            </div>
            <audio controls preload="none" className="mt-3 w-full" src={`/api/media/${item.source_id}`} />
            <p className="muted mt-2 text-sm">
              This recording is waiting for voice processing. It is transcribed inside the overnight window.
            </p>
          </Card>
        ))}

        {sources.data && audio.length === 0 ? (
          <EmptyState title="No recordings yet">Capture a conversation from the phone to create the first recording.</EmptyState>
        ) : null}
      </div>
    </>
  );
}
