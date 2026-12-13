"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Camera, FlaskConical, ScanFace, Upload, UserRoundCheck } from "lucide-react";
import { useRef, useState } from "react";
import { api, type Person } from "@/lib/api";
import { Badge, Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

type Source = { source_id: string; modality: string; captured_at?: string; sha256?: string; available?: boolean };
type TestFace = {
  status: string;
  name: string | null;
  person_id: string | null;
  score: number | null;
  bbox: number[] | null;
  quality?: { score?: number; usable?: boolean; reason?: string | null } | null;
};
type TestResult = { faces: TestFace[]; count: number; timing_ms: number; errors: { stage?: string; error: string }[] };
type Sighting = {
  sighting_id: string;
  external_id?: string | null;
  status: string;
  confidence?: number | null;
  person_id?: string | null;
  person_name?: string | null;
  created_at?: string;
};

async function uploadPhoto(blob: Blob) {
  const form = new FormData();
  form.append("file", blob, "photo.jpg");
  form.append("modality", "photo");
  form.append("captured_at", new Date().toISOString());
  form.append("device_id", "web");
  return api<{ source_id: string }>("/api/capture", { method: "POST", body: form });
}

function faceLabel(face: TestFace) {
  if (face.status === "identified") return face.name || "Known person";
  if (face.status === "uncertain") return "Not sure who this is";
  if (face.status === "low_quality") return "Face too unclear";
  return "Unknown person";
}

function PhotoCard({ photo, people }: { photo: Source; people: Person[] }) {
  const qc = useQueryClient();
  const faces = useQuery({
    queryKey: ["photo-faces", photo.source_id],
    queryFn: () => api<Sighting[]>(`/api/photos/${photo.source_id}/faces`),
  });
  const assign = useMutation({
    mutationFn: ({ sightingId, personId }: { sightingId: string; personId: string }) =>
      api(`/api/faces/${sightingId}/assign`, {
        method: "POST",
        body: JSON.stringify({ person_id: personId }),
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["photo-faces", photo.source_id] });
      qc.invalidateQueries({ queryKey: ["people"] });
    },
  });
  const remove = useMutation({
    mutationFn: () => api(`/api/sources/${photo.source_id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["sources"] }),
  });
  const missing = photo.available === false;

  return (
    <Card className="!p-3">
      {missing ? (
        <div className="flex aspect-[4/3] w-full flex-col items-center justify-center gap-2 rounded-xl bg-paper p-4 text-center">
          <p className="font-medium">The photo file is missing</p>
          <p className="muted text-sm">
            This record points to a file that is no longer on the computer. You can remove the empty record.
          </p>
          <button className="btn !min-h-9 !py-1 text-sm" onClick={() => remove.mutate()} disabled={remove.isPending}>
            Remove record
          </button>
        </div>
      ) : (
        /* eslint-disable-next-line @next/next/no-img-element */
        <img src={`/api/media/${photo.source_id}`} alt="Original capture" className="aspect-[4/3] w-full rounded-xl object-cover" />
      )}
      {remove.error ? <ErrorNote error={remove.error} /> : null}
      <div className="mt-3 flex items-center justify-between gap-2 px-1">
        <p className="muted flex items-center gap-2"><Camera size={16} /> {photo.captured_at?.slice(0, 16) ?? "Time not recorded"}</p>
        {!missing ? (
          <a className="btn !min-h-9 !py-1 text-sm" href={`/api/media/${photo.source_id}`} target="_blank" rel="noreferrer">Open</a>
        ) : null}
      </div>
      <div className="mt-2 space-y-2 px-1">
        {faces.isLoading ? <p className="muted text-sm">Checking faces…</p> : null}
        {faces.data && faces.data.length === 0 ? (
          <p className="muted text-sm">No faces recorded for this photo yet.</p>
        ) : null}
        {(faces.data ?? []).map((s) => (
          <div key={s.sighting_id} className="rounded-lg bg-paper p-2 text-sm">
            <p className="flex flex-wrap items-center gap-2">
              <ScanFace size={15} />
              {s.person_name || (s.status === "unknown" ? "Unknown person" : s.status)}
              <Badge tone={s.status === "identified" ? undefined : "amber"}>{s.status}</Badge>
              {s.confidence ? <span className="muted">{Math.round(s.confidence * 100)}% match</span> : null}
            </p>
            {s.status !== "identified" || !s.person_id ? (
              <select
                className="input mt-1 !min-h-9 !py-1 text-sm"
                defaultValue=""
                disabled={assign.isPending}
                onChange={(e) => e.target.value && assign.mutate({ sightingId: s.sighting_id, personId: e.target.value })}
              >
                <option value="">Who is this?</option>
                {people.map((p) => (
                  <option key={p.person_id} value={p.person_id}>{p.name || p.display_name}</option>
                ))}
              </select>
            ) : null}
          </div>
        ))}
        {assign.error ? <ErrorNote error={assign.error} /> : null}
      </div>
    </Card>
  );
}

export default function PhotosPage() {
  const qc = useQueryClient();
  const sources = useQuery({ queryKey: ["sources"], queryFn: () => api<Source[]>("/api/sources") });
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/people") });
  const photos = (sources.data ?? []).filter((s) => s.modality === "photo");
  const input = useRef<HTMLInputElement>(null);
  const testInput = useRef<HTMLInputElement>(null);
  const [cameraOn, setCameraOn] = useState(false);
  const video = useRef<HTMLVideoElement>(null);
  const [tested, setTested] = useState<{ file: File; result: TestResult } | null>(null);
  const upload = useMutation({
    mutationFn: uploadPhoto,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sources"] });
      stopCamera();
    },
  });
  const classify = useMutation({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file, file.name);
      return api<TestResult>("/api/photos/classify", { method: "POST", body: form });
    },
    onSuccess: (result, file) => setTested({ file, result }),
  });

  async function startCamera() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
      setCameraOn(true);
      requestAnimationFrame(() => {
        if (video.current) video.current.srcObject = stream;
      });
    } catch (err) {
      alert(`Camera unavailable: ${(err as Error).message}. You can still choose a photo file.`);
    }
  }

  function stopCamera() {
    const stream = video.current?.srcObject as MediaStream | null;
    stream?.getTracks().forEach((t) => t.stop());
    if (video.current) video.current.srcObject = null;
    setCameraOn(false);
  }

  function snap() {
    const el = video.current;
    if (!el) return;
    const canvas = document.createElement("canvas");
    canvas.width = el.videoWidth;
    canvas.height = el.videoHeight;
    canvas.getContext("2d")?.drawImage(el, 0, 0);
    canvas.toBlob((blob) => blob && upload.mutate(blob), "image/jpeg", 0.92);
  }

  return (
    <>
      <PageHeader title="Photos" subtitle="Original captures, stored before any AI processing. AI captions never overwrite the file." />
      <div className="mb-6 flex flex-wrap gap-3">
        <button className="btn btn-primary" onClick={cameraOn ? stopCamera : startCamera}>
          <Camera size={18} /> {cameraOn ? "Stop camera" : "Open camera"}
        </button>
        <button className="btn" onClick={() => input.current?.click()}>
          <Upload size={18} /> Upload photo
        </button>
        <button className="btn" onClick={() => testInput.current?.click()} disabled={classify.isPending}>
          <FlaskConical size={18} /> {classify.isPending ? "Testing…" : "Test Classification"}
        </button>
        <input ref={input} type="file" accept="image/*" capture="environment" className="hidden"
          onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])} />
        <input ref={testInput} type="file" accept="image/jpeg,image/png" className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) classify.mutate(file);
            e.target.value = "";
          }} />
      </div>
      {cameraOn ? (
        <Card className="mb-6 space-y-3">
          <video ref={video} autoPlay playsInline muted className="w-full max-w-xl rounded-xl bg-black" />
          <button className="btn btn-primary btn-big" onClick={snap} disabled={upload.isPending}>
            <Camera size={22} /> {upload.isPending ? "Saving…" : "Take photo"}
          </button>
        </Card>
      ) : null}
      {upload.error ? <ErrorNote error={upload.error} /> : null}
      {classify.error ? <ErrorNote error={classify.error} /> : null}

      {tested ? (
        <Card className="mb-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-xl">Classification test — {tested.file.name}</h2>
              <p className="muted">
                Real local model run on this file. Nothing has been saved to the gallery yet.
                {tested.result.timing_ms ? ` Took ${(tested.result.timing_ms / 1000).toFixed(1)} s.` : ""}
              </p>
            </div>
            <div className="flex gap-2">
              <button className="btn" onClick={() => setTested(null)}>Close</button>
              <button
                className="btn btn-primary"
                disabled={upload.isPending}
                onClick={() => {
                  upload.mutate(tested.file);
                  setTested(null);
                }}
              >
                <UserRoundCheck size={18} /> Save this photo
              </button>
            </div>
          </div>
          {tested.result.errors.length > 0 ? (
            <div className="mt-3 rounded-xl bg-amber-soft p-3 text-[15px] text-[#7a4d0c]">
              {tested.result.errors.map((e, i) => (
                <p key={i}>{e.stage ? `${e.stage}: ` : ""}{e.error}</p>
              ))}
            </div>
          ) : null}
          <p className="mt-3 text-lg font-medium">
            {tested.result.count === 0
              ? "No faces found in this photo."
              : `${tested.result.count} face${tested.result.count === 1 ? "" : "s"} found`}
          </p>
          <ul className="mt-2 space-y-2">
            {tested.result.faces.map((face, i) => (
              <li key={i} className="rounded-xl bg-paper p-3">
                <p className="flex flex-wrap items-center gap-2 font-medium">
                  Face {i + 1}: {faceLabel(face)}
                  <Badge tone={face.status === "identified" ? undefined : "amber"}>{face.status}</Badge>
                  {face.score != null ? <span className="muted">{Math.round(face.score * 100)}% similarity</span> : null}
                </p>
                <p className="muted text-[14px]">
                  {face.quality?.usable === false
                    ? `Not usable: ${face.quality.reason}`
                    : face.quality?.score != null
                      ? `Image quality ${Math.round(face.quality.score * 100)}%`
                      : ""}
                  {Array.isArray(face.bbox) ? ` · position ${face.bbox.map((v) => Math.round(v)).join(", ")}` : ""}
                </p>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}

      {sources.isLoading ? <Spinner /> : null}
      {sources.error ? <ErrorNote error={sources.error} /> : null}
      {sources.data && photos.length === 0 ? (
        <EmptyState title="No photos yet">Capture a photo from the camera or upload one to start the gallery.</EmptyState>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {photos.map((photo) => (
          <PhotoCard key={photo.source_id} photo={photo} people={people.data ?? []} />
        ))}
      </div>
    </>
  );
}
