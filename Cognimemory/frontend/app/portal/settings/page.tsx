"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LogOut, ShieldCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { api, type User } from "@/lib/api";

const ROLE_LABEL: Record<string, string> = {
  family: "Family member",
  readonly: "View only",
  admin: "Administrator",
  patient: "The person you care for",
};

export default function PortalSettings() {
  const router = useRouter();
  const qc = useQueryClient();
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/api/auth/me"), retry: false });
  const logout = useMutation({
    mutationFn: () => api("/api/auth/logout", { method: "POST" }),
    onSuccess: () => {
      qc.clear();
      router.push("/login");
    },
  });

  return (
    <div className="max-w-2xl space-y-6">
      <header>
        <h1 className="text-3xl">Your account</h1>
        <p className="muted mt-1">This account belongs to you. The administrator can change or remove it.</p>
      </header>
      <div className="card space-y-3">
        <p className="text-lg font-medium">{me.data?.display_name || me.data?.username || "Signed in"}</p>
        <p className="muted">
          Username: {me.data?.username ?? "—"} · Access: {ROLE_LABEL[me.data?.role ?? ""] ?? me.data?.role ?? "—"}
        </p>
        {Array.isArray(me.data?.permissions) && me.data.permissions.length > 0 ? (
          <div>
            <p className="mb-2 flex items-center gap-2 font-medium">
              <ShieldCheck size={18} /> What you can do
            </p>
            <div className="flex flex-wrap gap-2">
              {me.data.permissions.map((p) => (
                <span key={p} className="badge">{p.replaceAll("_", " ")}</span>
              ))}
            </div>
          </div>
        ) : null}
        <button className="btn mt-2" onClick={() => logout.mutate()} disabled={logout.isPending}>
          <LogOut size={18} /> {logout.isPending ? "Signing out…" : "Sign out"}
        </button>
      </div>
      <div className="card border-dashed">
        <p className="font-medium">About your data</p>
        <p className="muted mt-1">
          Memories, photos, recordings and reminders stay on the household computer. Your account only
          controls what you can see and change there.
        </p>
      </div>
    </div>
  );
}
