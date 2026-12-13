"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { HeartHandshake, LockKeyhole, UserPlus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";

type InviteInfo = { label: string; role: string; person_id: string | null; expires_at: string | null; status: string };

export default function JoinPage() {
  const router = useRouter();
  const [token] = useState(() => {
    if (typeof window === "undefined") return "";
    return new URLSearchParams(window.location.search).get("invite")?.trim() ?? "";
  });
  const [displayName, setDisplayName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const info = useQuery({
    queryKey: ["invite", token],
    queryFn: () => api<InviteInfo>(`/api/invites/${encodeURIComponent(token)}/check`),
    enabled: token.length > 0,
    retry: false,
  });
  const accept = useMutation({
    mutationFn: () =>
      api("/api/invites/" + encodeURIComponent(token) + "/accept", {
        method: "POST",
        body: JSON.stringify({ username, password, display_name: displayName }),
      }),
    onSuccess: () => router.push("/portal"),
  });

  return (
    <main className="flex min-h-screen items-center justify-center bg-paper px-4">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center gap-3">
          <span className="grid h-14 w-14 place-items-center rounded-2xl bg-teal text-white">
            <HeartHandshake size={28} />
          </span>
          <div>
            <p className="text-2xl font-semibold">Cognimemory</p>
            <p className="muted">A family memory companion that runs on your own computer.</p>
          </div>
        </div>
        <div className="card">
          {!token ? (
            <p className="rounded-xl bg-amber-soft p-3 text-[15px] text-[#7a4d0c]">
              This page needs an invitation link. Ask the caregiver for your personal link.
            </p>
          ) : info.isLoading ? (
            <p>Checking your invitation…</p>
          ) : info.error ? (
            <div className="space-y-3">
              <p className="rounded-xl bg-amber-soft p-3 text-[15px] text-[#7a4d0c]">
                {(info.error as Error).message || "This invitation link is not valid."}
              </p>
              <a href="/login" className="btn w-full">Go to sign in</a>
            </div>
          ) : (
            <form
              className="space-y-4"
              onSubmit={(e) => {
                e.preventDefault();
                accept.mutate();
              }}
            >
              <h1 className="text-2xl">Welcome{info.data?.label ? `, ${info.data.label}` : ""}</h1>
              <p className="muted">
                You have been invited as {info.data?.role === "readonly" ? "a view-only family member" : "a family member"}.
                Choose your own name and password — nobody else can see them.
              </p>
              <label className="block">
                <span className="mb-1 block text-[15px] font-medium">Your name</span>
                <input className="input" value={displayName} onChange={(e) => setDisplayName(e.target.value)}
                  autoComplete="name" placeholder="e.g. Nikhil" required />
              </label>
              <label className="block">
                <span className="mb-1 block text-[15px] font-medium">Username</span>
                <input className="input" value={username} onChange={(e) => setUsername(e.target.value)}
                  autoComplete="username" required />
              </label>
              <label className="block">
                <span className="mb-1 block text-[15px] font-medium">Password</span>
                <input className="input" type="password" value={password}
                  onChange={(e) => setPassword(e.target.value)} autoComplete="new-password"
                  minLength={8} required />
                <span className="muted">At least 8 characters.</span>
              </label>
              {accept.error ? (
                <p className="rounded-xl bg-amber-soft p-3 text-[15px] text-[#7a4d0c]">
                  {(accept.error as Error).message || "Could not create your account."}
                </p>
              ) : null}
              <button className="btn btn-primary w-full" disabled={accept.isPending}>
                <UserPlus size={18} />
                {accept.isPending ? "Creating your account…" : "Join the family"}
              </button>
              <p className="muted flex items-center gap-2">
                <LockKeyhole size={15} /> Your memories stay on the household computer.
              </p>
            </form>
          )}
        </div>
      </div>
    </main>
  );
}
