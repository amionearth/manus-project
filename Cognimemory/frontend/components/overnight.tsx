"use client";
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Moon } from "lucide-react";
import { api, formatWhen } from "@/lib/api";
import { Badge, Card, ErrorNote, Spinner } from "@/components/ui";

type Processing = {
  enabled: boolean;
  start: string;
  end: string;
  in_window: boolean;
  next_window: string;
  queued_for_night: number;
  waiting_for_next_window: number;
};

function hhmmLabel(value: string) {
  const [h, m] = value.split(":");
  const hour = Number(h);
  const suffix = hour >= 12 ? "pm" : "am";
  const display = hour % 12 === 0 ? 12 : hour % 12;
  return `${display}:${m} ${suffix}`;
}

export function OvernightProcessing() {
  const qc = useQueryClient();
  const processing = useQuery({ queryKey: ["processing"], queryFn: () => api<Processing>("/api/processing") });
  const [enabled, setEnabled] = useState(false);
  const [start, setStart] = useState("02:00");
  const [end, setEnd] = useState("05:00");

  useEffect(() => {
    if (!processing.data) return;
    setEnabled(processing.data.enabled);
    setStart(processing.data.start);
    setEnd(processing.data.end);
  }, [processing.data]);

  const save = useMutation({
    mutationFn: () => api<Processing>("/api/processing", { method: "PATCH", body: JSON.stringify({ enabled, start, end }) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["processing"] }),
  });

  if (processing.isLoading) return <Card><Spinner /></Card>;
  if (processing.error) return <Card><ErrorNote error={processing.error} /></Card>;
  const data = processing.data;

  return (
    <Card>
      <h2 className="flex items-center gap-2"><Moon size={20} className="text-teal" /> Overnight processing</h2>
      <p className="muted mt-2">
        Photos, faces and voices are analysed overnight so the computer is not busy during the day.
        New photos wait in the queue and are processed inside this window. If the computer is off,
        the work resumes automatically at the next window.
      </p>
      {data ? (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Badge tone={data.enabled ? "amber" : "muted"}>{data.enabled ? "Overnight queue on" : "Overnight queue off"}</Badge>
          <Badge tone={data.in_window ? "amber" : "muted"}>{data.in_window ? "Inside the window now" : "Outside the window"}</Badge>
          <span className="muted text-sm">Next window: {formatWhen(data.next_window, { withTime: true })}</span>
          <span className="muted text-sm">{data.queued_for_night} photo job(s) waiting ({data.waiting_for_next_window} for the next window)</span>
        </div>
      ) : null}
      <div className="mt-4 grid gap-4 sm:grid-cols-3">
        <label className="flex items-center gap-2 text-sm font-medium">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} className="h-5 w-5" />
          Use overnight window
        </label>
        <label className="text-sm font-medium">
          Start
          <input type="time" className="input mt-1 w-full" value={start} onChange={(e) => setStart(e.target.value)} />
        </label>
        <label className="text-sm font-medium">
          End
          <input type="time" className="input mt-1 w-full" value={end} onChange={(e) => setEnd(e.target.value)} />
        </label>
      </div>
      <p className="muted mt-2 text-sm">
        Currently {hhmmLabel(start)} to {hhmmLabel(end)}. Times are in this computer&apos;s local time.
      </p>
      <button className="btn mt-4" onClick={() => save.mutate()} disabled={save.isPending}>
        {save.isPending ? "Saving…" : "Save overnight settings"}
      </button>
      {save.isSuccess ? <p className="muted mt-3 text-sm">Saved. New photos will be processed inside the window.</p> : null}
      {save.error ? <ErrorNote error={save.error} /> : null}
    </Card>
  );
}
