"use client";

import { useQuery } from "@tanstack/react-query";
import { Mic2 } from "lucide-react";
import { api } from "@/lib/api";
import { Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

type Source = { source_id: string; modality: string; captured_at?: string; sha256?: string };

export default function AudioPage() {
  const sources = useQuery({ queryKey: ["sources"], queryFn: () => api<Source[]>("/api/sources") });
  const audio = (sources.data ?? []).filter((s) => s.modality === "audio");

  return (
    <>
      <PageHeader title="Audio" subtitle="Original recordings and their transcripts. Speaker names appear only after a caregiver confirms them." />
      {sources.isLoading ? <Spinner /> : null}
      {sources.error ? <ErrorNote error={sources.error} /> : null}
      {sources.data && audio.length === 0 ? (
        <EmptyState title="No recordings yet">Capture a conversation from the phone to create the first recording.</EmptyState>
      ) : null}
      <div className="space-y-4">
        {audio.map((item) => (
          <Card key={item.source_id}>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="flex items-center gap-2 font-medium"><Mic2 size={18} /> {item.captured_at?.slice(0, 16) ?? "Time not recorded"}</p>
              <a className="btn !min-h-9 !py-1 text-sm" href={`/api/media/${item.source_id}`} target="_blank" rel="noreferrer">Download</a>
            </div>
            <audio controls className="mt-3 w-full" src={`/api/media/${item.source_id}`} />
          </Card>
        ))}
      </div>
    </>
  );
}
