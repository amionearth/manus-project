"use client";

import { useMutation } from "@tanstack/react-query";
import { HeartHandshake, LockKeyhole, UserPlus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState(() => {
    if (typeof window === "undefined") return "";
    return new URLSearchParams(window.location.search).get("user")?.trim().toLowerCase() ?? "";
  });
  const [displayName, setDisplayName] = useState("");
  const [fromLink] = useState(
    () => typeof window !== "undefined" && new URLSearchParams(window.location.search).has("user"),
  );
  const [password, setPassword] = useState("");
  const login = useMutation({
    mutationFn: () =>
      api<{ user: { role: string } }>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      }),
    onSuccess: (data) => router.push(homeFor(data.user.role)),
  });
  const register = useMutation({
    mutationFn: () =>
      api<{ user: { role: string } }>("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({ username, password, display_name: displayName }),
      }),
    onSuccess: (data) => router.push(homeFor(data.user.role)),
  });
  const active = mode === "login" ? login : register;

  function homeFor(role: string): string {
    if (role === "patient") return "/patient";
    if (role === "family" || role === "readonly") return "/portal";
    return "/overview";
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-paper px-4">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center gap-3">
          <span className="grid h-14 w-14 place-items-center rounded-2xl bg-teal text-white">
            <HeartHandshake size={28} />
          </span>
          <div>
            <p className="text-2xl font-semibold">Cognimemory</p>
            <p className="muted">Your memories stay on this computer.</p>
          </div>
        </div>
        <div className="card">
          <div className="mb-5 grid grid-cols-2 gap-1 rounded-xl bg-paper p-1">
            <button type="button" className={`btn !min-h-10 ${mode === "login" ? "btn-primary" : "!border-transparent !bg-transparent"}`}
              onClick={() => setMode("login")}>Sign in</button>
            <button type="button" className={`btn !min-h-10 ${mode === "register" ? "btn-primary" : "!border-transparent !bg-transparent"}`}
              onClick={() => setMode("register")}>Create account</button>
          </div>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              active.mutate();
            }}
          >
            <h1 className="text-2xl">{mode === "login" ? "Welcome back" : "Create a family account"}</h1>
            {fromLink && mode === "login" ? (
              <p className="rounded-xl bg-paper p-3 text-[15px]">
                Your username is filled in from your link — just type your password.
              </p>
            ) : null}
            {mode === "register" ? (
              <label className="block">
                <span className="mb-1 block text-[15px] font-medium">Your name</span>
                <input className="input" value={displayName} onChange={(e) => setDisplayName(e.target.value)}
                  autoComplete="name" placeholder="e.g. Nikhil" />
              </label>
            ) : null}
            <label className="block">
              <span className="mb-1 block text-[15px] font-medium">Username</span>
              <input className="input" value={username} onChange={(e) => setUsername(e.target.value)}
                autoComplete="username" required />
            </label>
            <label className="block">
              <span className="mb-1 block text-[15px] font-medium">Password</span>
              <input className="input" type="password" value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                minLength={mode === "register" ? 8 : undefined} required />
              {mode === "register" ? <span className="muted">At least 8 characters.</span> : null}
            </label>
            {active.isError ? (
              <p className="rounded-xl bg-amber-soft p-3 text-[15px] text-[#7a4d0c]">
                {(active.error as Error).message || "Sign-in failed."}
              </p>
            ) : null}
            <button className="btn btn-primary w-full" disabled={active.isPending}>
              {mode === "login" ? <LockKeyhole size={18} /> : <UserPlus size={18} />}
              {active.isPending ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}
            </button>
            <p className="muted">
              New accounts get family access (timeline, photos, questions, tasks). An administrator can
              change roles or disable accounts. There is no cloud login.
            </p>
          </form>
        </div>
        <div className="card mt-4 border-dashed">
          <p className="text-[15px] font-semibold uppercase tracking-wide text-teal">Demo household</p>
          <p className="muted mt-1 text-[15px]">
            DEMO ACCOUNT — all people, memories and messages are fictional. Open a view to test both sides.
          </p>
          <div className="mt-3 grid grid-cols-2 gap-2">
            {[
              ["lakshmi", "Lakshmi (patient)"],
              ["anu", "Anu (daughter)"],
              ["rahul", "Rahul (son)"],
              ["meera", "Meera (caregiver)"],
            ].map(([user, label]) => (
              <button
                key={user}
                type="button"
                className="btn !min-h-10 !py-2 text-[15px]"
                onClick={() => {
                  setMode("login");
                  setUsername(user);
                  setPassword("Demo1234!");
                }}
              >
                {label}
              </button>
            ))}
          </div>
          <p className="muted mt-2 text-[14px]">Password for every demo account: Demo1234!</p>
        </div>
      </div>
    </main>
  );
}
