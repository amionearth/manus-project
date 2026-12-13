"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Camera, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { api } from "@/lib/api";
import { Card, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui";

type Source = { source_id: string; modality: string; captured_at?: string; sha256?: string };

async function uploadPhoto(blob: Blob) {
  const form = new FormData();
  form.append("file", blob, "photo.jpg");
  form.append("modality", "photo");
  form.append("captured_at", new Date().toISOString());
  form.append("device_id", "web");
  return api<{ source_id: string }>("/api/capture", { method: "POST", body: form });
}

export default function PhotosPage() {
  const qc = useQueryClient();
  const sources = useQuery({ queryKey: ["sources"], queryFn: () => api<Source[]>("/api/sources") });
  const photos = (sources.data ?? []).filter((s) => s.modality === "photo");
  const input = useRef<HTMLInputElement>(null);
  const [cameraOn, setCameraOn] = useState(false);
  const video = useRef<HTMLVideoElement>(null);
  const upload = useMutation({
    mutationFn: uploadPhoto,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sources"] });
      stopCamera();
    },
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
        <input ref={input} type="file" accept="image/*" capture="environment" className="hidden"
          onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])} />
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
      {sources.isLoading ? <Spinner /> : null}
      {sources.error ? <ErrorNote error={sources.error} /> : null}
      {sources.data && photos.length === 0 ? (
        <EmptyState title="No photos yet">Capture a photo from the camera or upload one to start the gallery.</EmptyState>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {photos.map((photo) => (
          <Card key={photo.source_id} className="!p-3">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={`/api/media/${photo.source_id}`} alt="Original capture" className="aspect-[4/3] w-full rounded-xl object-cover" />
            <div className="mt-3 flex items-center justify-between gap-2 px-1">
              <p className="muted flex items-center gap-2"><Camera size={16} /> {photo.captured_at?.slice(0, 16) ?? "Time not recorded"}</p>
              <a className="btn !min-h-9 !py-1 text-sm" href={`/api/media/${photo.source_id}`} target="_blank" rel="noreferrer">Open</a>
            </div>
          </Card>
        ))}
      </div>
    </>
  );
}
