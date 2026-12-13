"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Link2, RefreshCw, UserPlus, XCircle } from "lucide-react";
import { useState } from "react";
import { api, formatWhen, type User } from "@/lib/api";
import { Badge, Card, ErrorNote, Spinner } from "@/components/ui";

export type Invite = {
  invite_id: string;
  token: string;
  label: string;
  role: string;
  person_id: string | null;
  created_at: string;
  expires_at: string | null;
  revoked_at: string | null;
  used_at: string | null;
  status: "active" | "revoked" | "used" | "expired";
};
type PublicAccess = { state: string; mode: string; public_url: string | null; permanent: boolean };
type ManagedAccount = User & { disabled?: boolean; person_id?: string | null };

const STATUS_TONE: Record<Invite["status"], "amber" | "muted" | undefined> = {
  active: undefined,
  used: "muted",
  revoked: "muted",
  expired: "amber",
};

function copyText(text: string) {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
  window.prompt("Copy this link", text);
  return Promise.resolve();
}

export function InviteLinks() {
  const qc = useQueryClient();
  const [label, setLabel] = useState("");
  const [role, setRole] = useState("family");
  const [copied, setCopied] = useState<string | null>(null);
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/api/auth/me"), retry: false });
  const canManage = (me.data?.permissions ?? []).includes("manage_users");
  const access = useQuery({ queryKey: ["public-access"], queryFn: () => api<PublicAccess>("/api/public/status"), enabled: canManage });
  const invites = useQuery({
    queryKey: ["invites"],
    queryFn: () => api<Invite[]>("/api/invites"),
    enabled: canManage,
  });
  const accounts = useQuery({
    queryKey: ["users"],
    queryFn: () => api<ManagedAccount[]>("/api/users"),
    enabled: canManage,
  });
  const create = useMutation({
    mutationFn: () =>
      api<Invite>("/api/invites", { method: "POST", body: JSON.stringify({ label, role }) }),
    onSuccess: () => {
      setLabel("");
      qc.invalidateQueries({ queryKey: ["invites"] });
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`/api/invites/${id}/revoke`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["invites"] }),
  });
  const regenerate = useMutation({
    mutationFn: (id: string) => api(`/api/invites/${id}/regenerate`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["invites"] }),
  });
  const revokeAccount = useMutation({
    mutationFn: (id: string) => api(`/api/users/${id}/revoke`, { method: "POST" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["users"] });
      qc.invalidateQueries({ queryKey: ["people"] });
    },
  });

  if (!canManage) return null;
  const rows = invites.data ?? [];
  const publicUrl = access.data?.state === "connected" ? access.data.public_url : null;

  return (
    <Card className="mb-6">
      <div className="mb-3 flex items-center gap-2">
        <Link2 size={20} className="text-teal" />
        <h2>Invitation links</h2>
        <Badge tone="amber">{rows.filter((r) => r.status === "active").length} active</Badge>
      </div>
      <p className="muted mb-4">
        Each link creates one personal account. The new member picks their own name and password, and the
        link stops working once it is used or you revoke it. Links use the configured HTTPS address, never this computer&apos;s local address.
      </p>
      {!publicUrl ? (
        <p className="mb-4 rounded-xl bg-amber-soft p-3 text-sm text-[#7a4d0c]">
          No public HTTPS address is connected yet. Configure a Cloudflare hostname or start a Quick Tunnel;
          links will remain hidden until a safe public URL is available.
        </p>
      ) : (
        <p className="mb-4 text-sm text-teal">
          Links use {publicUrl}{access.data?.permanent ? " (permanent hostname)" : " (temporary Quick Tunnel; may change)"}.
        </p>
      )}
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <label className="min-w-[220px] flex-1">
          <span className="mb-1 block text-[15px] font-medium">Who is this for?</span>
          <input className="input" value={label} onChange={(e) => setLabel(e.target.value)}
            placeholder="e.g. Nikhil (son)" />
        </label>
        <label>
          <span className="mb-1 block text-[15px] font-medium">Access</span>
          <select className="input" value={role} onChange={(e) => setRole(e.target.value)}>
            <option value="family">Family — can add and change things</option>
            <option value="readonly">View only</option>
          </select>
        </label>
        <button className="btn btn-primary" disabled={create.isPending}>
          <UserPlus size={18} /> {create.isPending ? "Creating…" : "Create link"}
        </button>
      </form>
      {create.error ? <div className="mt-3"><ErrorNote error={create.error} /></div> : null}
      {revoke.error ? <div className="mt-3"><ErrorNote error={revoke.error} /></div> : null}
      {regenerate.error ? <div className="mt-3"><ErrorNote error={regenerate.error} /></div> : null}
      {revokeAccount.error ? <div className="mt-3"><ErrorNote error={revokeAccount.error} /></div> : null}

      <div className="mt-5 space-y-3">
        {invites.isLoading ? <Spinner /> : null}
        {rows.length === 0 && !invites.isLoading ? (
          <p className="muted">No invitation links yet.</p>
        ) : null}
        {rows.map((invite) => {
          const href = publicUrl
            ? `${publicUrl.replace(/\/$/, "")}/invite/${encodeURIComponent(invite.token)}`
            : "";
          return (
            <div key={invite.invite_id} className="rounded-xl border border-line p-4">
              <div className="flex flex-wrap items-center gap-2">
                <p className="font-medium">{invite.label || "Family member"}</p>
                <Badge tone={STATUS_TONE[invite.status]}>{invite.status}</Badge>
                <span className="muted text-[14px]">
                  {invite.role === "readonly" ? "view only" : "family"}
                  {invite.status === "active" && invite.expires_at
                    ? ` · works until ${formatWhen(invite.expires_at, { withTime: false })}`
                    : ""}
                </span>
              </div>
              {invite.status === "active" ? (
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  {href ? <a href={href} className="break-all text-[13px] text-teal underline">{href}</a> : null}
                  <button type="button" className="btn !min-h-8 !px-2 !py-1 text-[13px]"
                    disabled={!href}
                    onClick={async () => {
                      await copyText(href);
                      setCopied(invite.invite_id);
                      window.setTimeout(() => setCopied(null), 2000);
                    }}>
                    {copied === invite.invite_id ? <Check size={14} /> : <Copy size={14} />}
                    {copied === invite.invite_id ? "Copied" : "Copy"}
                  </button>
                  <button type="button" className="btn !min-h-8 !px-2 !py-1 text-[13px]"
                    onClick={() => regenerate.mutate(invite.invite_id)} disabled={regenerate.isPending}>
                    <RefreshCw size={14} /> New link
                  </button>
                  <button type="button" className="btn !min-h-8 !px-2 !py-1 text-[13px]"
                    onClick={() => revoke.mutate(invite.invite_id)} disabled={revoke.isPending}>
                    <XCircle size={14} /> Revoke
                  </button>
                </div>
              ) : (
                <p className="muted mt-1 text-[14px]">
                  {invite.status === "used"
                    ? "Already used to create an account."
                    : invite.status === "revoked"
                      ? "Revoked — this link no longer works."
                      : "Expired — create a new link if it is still needed."}
                </p>
              )}
            </div>
          );
        })}
      </div>
      <div className="mt-6 border-t border-line pt-5">
        <h3 className="mb-2 font-semibold">Family accounts</h3>
        <p className="muted mb-3 text-sm">Revoking an account immediately ends its active sessions. It does not delete the shared household memories.</p>
        {accounts.isLoading ? <Spinner /> : null}
        <div className="space-y-2">
          {(accounts.data ?? []).filter((account) => account.role !== "admin").map((account) => (
            <div key={account.user_id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line p-3">
              <div>
                <p className="font-medium">{account.display_name || account.username}</p>
                <p className="muted text-sm">@{account.username} · {account.role === "readonly" ? "view only" : "family"} · {account.disabled ? "access revoked" : "active"}</p>
              </div>
              {!account.disabled ? (
                <button type="button" className="btn !min-h-9 !py-1 text-sm" disabled={revokeAccount.isPending}
                  onClick={() => {
                    if (window.confirm(`Revoke access for ${account.display_name || account.username}? Their active sessions will end immediately.`)) {
                      revokeAccount.mutate(account.user_id);
                    }
                  }}>Revoke access</button>
              ) : null}
            </div>
          ))}
          {!accounts.isLoading && (accounts.data ?? []).filter((account) => account.role !== "admin").length === 0
            ? <p className="muted">No family accounts yet.</p> : null}
        </div>
      </div>
    </Card>
  );
}

