"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, RefreshCw, Smartphone, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type User } from "@/lib/api";
import { Badge, Card } from "@/components/ui";

type Session = {
  session_id: string;
  token: string;
  url: string;
  qr_data_url: string;
  expires_at: string;
  mode: string;
  local_ip: string;
  host_name: string;
};
type Status = { status: string; device_name?: string; platform?: string; expires_at?: string };
type Device = {
  device_id: string; name: string; platform: string; mode: string; created_at: string;
  last_seen: string | null; last_upload: string | null; revoked_at: string | null;
};

const LABEL: Record<string, string> = {
  waiting: "Waiting for device…",
  detected: "Device detected — approve it",
  approved: "Pairing successful — phone is finishing…",
  paired: "Pairing successful",
  expired: "Pairing expired",
  cancelled: "Pairing cancelled",
  failed: "Pairing failed",
};

export function DevicesPanel() {
  const qc = useQueryClient();
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState<string | null>(null);

  const me = useQuery({
    queryKey: ["me"],
    queryFn: () => api<User>("/api/auth/me"),
    retry: false,
  });
  const canPair = me.data?.permissions?.includes("pair_devices") ?? false;

  const devices = useQuery({
    queryKey: ["devices"],
    queryFn: () => api<Device[]>("/api/devices"),
    refetchInterval: 10_000,
    enabled: canPair,
  });

  const [mode, setMode] = useState<"lan" | "remote">("lan");
  const create = useMutation({
    mutationFn: (m: "lan" | "remote") => api<Session>("/api/pairing/sessions", { method: "POST", body: JSON.stringify({ mode: m }) }),
    onSuccess: (data) => { setSession(data); setError(null); },
    onError: (err: Error) => setError(err.message),
  });

  const approve = useMutation({
    mutationFn: (id: string) => api<Status>(`/api/pairing/sessions/${id}/approve`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["devices"] }),
    onError: (err: Error) => setError(err.message),
  });
  const cancel = useMutation({
    mutationFn: (id: string) => api<Status>(`/api/pairing/sessions/${id}/cancel`, { method: "POST" }),
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`/api/devices/${id}/revoke`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["devices"] }),
  });

  const status = useQuery({
    queryKey: ["pairing", session?.session_id],
    queryFn: () => api<Status>(`/api/pairing/sessions/${session!.session_id}`),
    enabled: !!session,
    refetchInterval: (q) => {
      const s = q.state.data?.status;
      return s === "waiting" || s === "detected" || s === "approved" ? 2000 : false;
    },
  });

  const finish = useCallback(() => {
    qc.invalidateQueries({ queryKey: ["devices"] });
  }, [qc]);

  useEffect(() => {
    if (status.data?.status === "paired") finish();
  }, [status.data?.status, finish]);

  const state = session ? status.data?.status ?? "waiting" : null;

  if (!me.isLoading && !canPair) {
    return (
      <Card className="lg:col-span-2">
        <h2 className="flex items-center gap-2"><Smartphone size={20} className="text-teal" /> Phones &amp; tablets</h2>
        <p className="mt-3 rounded-xl bg-paper p-4 text-[15px]">
          A phone can only be paired by a family member or a caregiver, so this part is hidden
          on your account.
        </p>
        <p className="muted mt-2 text-[15px]">
          Ask a family member to sign in and press <b>Add device</b> here, or sign in with the
          family account yourself.
        </p>
      </Card>
    );
  }

  return (
    <Card className="lg:col-span-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="flex items-center gap-2"><Smartphone size={20} className="text-teal" /> Phones &amp; tablets</h2>
        {!session ? (
          <div className="flex flex-wrap gap-2">
            <select className="input !w-auto !min-h-11" value={mode} onChange={(e) => setMode(e.target.value as "lan" | "remote")}
              aria-label="Connection mode">
              <option value="lan">Same Wi-Fi</option>
              <option value="remote">Remote (Cloudflare tunnel)</option>
            </select>
            <button className="btn btn-primary" onClick={() => create.mutate(mode)} disabled={create.isPending}>
              <Smartphone size={18} /> {create.isPending ? "Preparing…" : "Add device"}
            </button>
          </div>
        ) : null}
      </div>

      {error ? <p className="mt-3 rounded-xl bg-amber-soft p-3 text-[15px] text-[#7a4d0c]">{error}</p> : null}

      {session ? (
        <div className="mt-4 rounded-2xl border border-[#e6e3da] p-4">
          <div className="grid gap-4 sm:grid-cols-[220px_1fr]">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={session.qr_data_url} alt="Pairing QR code" className="w-full max-w-[220px] rounded-xl bg-white p-2" />
            <div>
              <p className="text-lg font-semibold">{LABEL[state ?? "waiting"]}</p>
              <ol className="mt-2 list-decimal space-y-1 pl-5 text-[15px] text-muted">
                <li>Connect the phone to the same Wi-Fi as this computer.</li>
                <li>Scan this code with the phone camera (or open the address below).</li>
                <li>On the phone, tap <b>Pair this phone</b>.</li>
                <li>Press <b>Approve</b> here when the phone appears.</li>
              </ol>
              <p className="mt-2 text-sm break-all text-muted">
                Address: <b>{session.url.split("#")[0]}</b>
              </p>
              <p className="text-sm text-muted">Expires {new Date(session.expires_at).toLocaleTimeString()} · {session.mode === "remote" ? "Remote (Cloudflare tunnel)" : "Same Wi-Fi"} mode</p>
              <div className="mt-3 flex flex-wrap gap-2">
                {state === "detected" ? (
                  <button className="btn btn-primary" onClick={() => approve.mutate(session.session_id)} disabled={approve.isPending}>
                    <CheckCircle2 size={18} /> Approve “{status.data?.device_name || "phone"}”
                  </button>
                ) : null}
                <button className="btn" onClick={() => { cancel.mutate(session.session_id); create.mutate(session.mode as "lan" | "remote"); }}>
                  <RefreshCw size={18} /> New code
                </button>
                <button className="btn" onClick={() => { cancel.mutate(session.session_id); setSession(null); }}>
                  <X size={18} /> Close
                </button>
              </div>
            </div>
          </div>
        </div>
      ) : null}

      <div className="mt-5 space-y-2">
        {devices.isLoading ? <p className="muted">Loading devices…</p> : null}
        {(devices.data ?? []).length === 0 && !devices.isLoading ? (
          <p className="muted">No devices paired yet.</p>
        ) : null}
        {(devices.data ?? []).map((d) => (
          <div key={d.device_id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-paper p-3">
            <div>
              <p className="font-medium">{d.name} {d.revoked_at ? <Badge tone="amber">revoked</Badge> : <Badge tone="teal">active</Badge>}</p>
              <p className="text-sm text-muted">
                {d.platform || "unknown device"} · {d.mode} · paired {d.created_at.slice(0, 16).replace("T", " ")}
                {d.last_upload ? ` · last upload ${d.last_upload.slice(0, 16).replace("T", " ")}` : ""}
              </p>
            </div>
            {!d.revoked_at ? (
              <button className="btn !min-h-9 !py-1 text-sm" onClick={() => revoke.mutate(d.device_id)} disabled={revoke.isPending}>
                Disconnect
              </button>
            ) : null}
          </div>
        ))}
      </div>
    </Card>
  );
}
