"use client";
import { useQuery } from "@tanstack/react-query";
import { Copy, ExternalLink, Globe2 } from "lucide-react";
import { useState } from "react";
import { api, type User } from "@/lib/api";
import { Badge, Card, ErrorNote } from "@/components/ui";

type Status = { state: string; mode: string; public_url: string | null; permanent: boolean; detail: string };
export function PublicAccessCard() {
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/api/auth/me"), retry: false });
  const status = useQuery({ queryKey: ["public-access"], queryFn: () => api<Status>("/api/public/status"), refetchInterval: 15000 });
  const [copied, setCopied] = useState(false);
  if (!me.data?.permissions?.includes("manage_users")) return null;
  const online = status.data?.state === "connected";
  return (
    <Card className="mt-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="flex items-center gap-2"><Globe2 size={20} className="text-teal" /> Family access from anywhere</h2>
          <p className="muted mt-1">Only the connection is public. AI models, database, photos and recordings stay on this computer.</p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Badge tone={online ? undefined : "amber"}>{status.data?.state ?? "Checking"}</Badge>
            {status.data?.mode && status.data.mode !== "none" ? <Badge tone="muted">{status.data.mode === "quick" ? "Quick Tunnel" : "Named tunnel"}</Badge> : null}
            {status.data?.permanent === false && status.data?.public_url ? <span className="muted text-sm">Temporary URL; can change after restart.</span> : null}
          </div>
          {status.data?.public_url ? (
            <a className="mt-2 inline-flex items-center gap-1 break-all text-teal underline" href={status.data.public_url} target="_blank" rel="noreferrer">
              {status.data.public_url} <ExternalLink size={14} />
            </a>
          ) : <p className="mt-2 text-sm text-[#7a4d0c]">No safe public HTTPS URL is available. Local use continues normally.</p>}
          {status.data?.detail ? <p className="muted mt-1 text-sm">{status.data.detail}</p> : null}
          {status.error ? <ErrorNote error={status.error} /> : null}
        </div>
        {status.data?.public_url ? (
          <button className="btn" onClick={async () => { await navigator.clipboard.writeText(status.data!.public_url!); setCopied(true); setTimeout(() => setCopied(false), 1800); }}>
            <Copy size={16} /> {copied ? "Copied" : "Copy public address"}
          </button>
        ) : null}
      </div>
    </Card>
  );
}
