"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { FlaskConical, LogOut, ShieldCheck } from "lucide-react";
import { api, type User } from "@/lib/api";
import { Badge, Card, ErrorNote, PageHeader, Spinner } from "@/components/ui";
import { OvernightProcessing } from "@/components/overnight";

export default function SettingsPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/api/auth/me"), retry: false });
  const [resetState, setResetState] = useState<"idle" | "working" | "done" | "error">("idle");
  const [resetMessage, setResetMessage] = useState("");

  async function logout() {
    await api("/api/auth/logout", { method: "POST" });
    router.push("/login");
  }

  async function resetDemo() {
    setResetState("working");
    setResetMessage("");
    try {
      await api("/api/demo/reset", { method: "POST" });
      await qc.invalidateQueries();
      setResetState("done");
      setResetMessage("Demo household rebuilt. Sign in as lakshmi / Demo1234! to see it.");
    } catch (err) {
      setResetState("error");
      setResetMessage(err instanceof Error ? err.message : String(err));
    }
  }

  const canReset = Boolean(me.data?.permissions?.includes("delete_memories"));

  return (
    <>
      <PageHeader title="Privacy & Settings" subtitle="Your memories, recordings and photos never leave this computer unless you explicitly share one." />
      {me.isLoading ? <Spinner /> : null}
      {me.error ? <ErrorNote error={me.error} /> : null}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <h2>Signed in</h2>
          {me.data ? (
            <div className="mt-3 space-y-2">
              <p className="text-lg font-semibold">{me.data.display_name ?? me.data.username}</p>
              <Badge>{me.data.role.replaceAll("_", " ")}</Badge>
            </div>
          ) : <p className="muted mt-2">Not signed in.</p>}
          <button className="btn mt-5" onClick={logout}><LogOut size={18} /> Sign out</button>
        </Card>
        <Card>
          <h2 className="flex items-center gap-2"><ShieldCheck size={20} className="text-teal" /> Privacy</h2>
          <ul className="muted mt-3 list-disc space-y-2 pl-5">
            <li>All AI inference happens locally.</li>
            <li>Original media is stored before any processing.</li>
            <li>Caregivers control names, reminders and family access.</li>
            <li>Deleting a memory removes its evidence and derived records.</li>
          </ul>
        </Card>
        {canReset ? (
          <Card>
            <h2 className="flex items-center gap-2"><FlaskConical size={20} className="text-teal" /> Demo household</h2>
            <p className="muted mt-2">
              The demo household is entirely fictional (Lakshmi Menon, her daughter Anu, her son Rahul and
              caregiver Meera). Resetting rebuilds only those demo records; your own memories are never touched.
            </p>
            <button className="btn mt-4" onClick={resetDemo} disabled={resetState === "working"}>
              {resetState === "working" ? "Rebuilding…" : "Reset demo data"}
            </button>
            {resetMessage ? (
              <p className={`mt-3 text-sm ${resetState === "error" ? "text-red-600" : "muted"}`}>{resetMessage}</p>
            ) : null}
          </Card>
        ) : null}
        {canReset ? <OvernightProcessing /> : null}
      </div>
    </>
  );
}
