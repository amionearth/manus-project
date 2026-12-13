"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Link2, RefreshCw, UserPlus, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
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
  const [origin, setOrigin] = useState("");
  const [label, setLabel] = useState("");
  const [role, setRole] = useState("family");
  const [copied, setCopied] = useState<string | null>(null);
  useEffect(() => setOrigin(window.location.origin), []);

  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/api/auth/me"), retry: false });
  const canManage = (me.data?.permissions ?? []).includes("manage_users");
  const invites = useQuery({
    queryKey: ["invites"],
    queryFn: () => api<Invite[]>("/api/invites"),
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

  if (!canManage) return null;
  const rows = invites.data ?? [];

  return (
    <Card className="mb-6">
      <div className="mb-3 flex items-center gap-2">
        <Link2 size={20} className="text-teal" />
        <h2>Invitation links</h2>
        <Badge tone="amber">{rows.filter((r) => r.status === "active").length} active</Badge>
      </div>
      <p className="muted mb-4">
        Each link creates one personal account. The new member picks their own name and password, and the
        link stops working once it is used or you revoke it.
      </p>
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

      <div className="mt-5 space-y-3">
        {invites.isLoading ? <Spinner /> : null}
        {rows.length === 0 && !invites.isLoading ? (
          <p className="muted">No invitation links yet.</p>
        ) : null}
        {rows.map((invite) => {
          const href = `${origin || ""}/join?invite=${encodeURIComponent(invite.token)}`;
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
                  <a href={href} className="break-all text-[13px] text-teal underline">{href}</a>
                  <button type="button" className="btn !min-h-8 !px-2 !py-1 text-[13px]"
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
    </Card>
  );
}

