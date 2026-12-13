import type { ReactNode } from "react";

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <section className={`card ${className}`}>{children}</section>;
}

export function PageHeader({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle?: string;
  action?: ReactNode;
}) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1>{title}</h1>
        {subtitle ? <p className="muted mt-1 max-w-2xl">{subtitle}</p> : null}
      </div>
      {action}
    </header>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <p className="text-lg font-semibold">{title}</p>
      {children ? <div className="muted max-w-md">{children}</div> : null}
    </div>
  );
}

export function Badge({ children, tone = "teal" }: { children: ReactNode; tone?: "teal" | "amber" | "muted" }) {
  const cls =
    tone === "amber" ? "bg-amber-soft text-[#8a5a12]" : tone === "muted" ? "bg-[#f1f1eb] text-muted" : "badge";
  return <span className={`inline-flex rounded-full px-3 py-1 text-sm font-medium ${cls}`}>{children}</span>;
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="card">
      <p className="muted">{label}</p>
      <p className="mt-1 text-3xl font-semibold text-ink">{value}</p>
      {hint ? <p className="muted mt-1">{hint}</p> : null}
    </div>
  );
}

export function Spinner({ label = "Loading…" }: { label?: string }) {
  return <p className="muted animate-pulse py-8 text-center">{label}</p>;
}

export function ErrorNote({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : String(error);
  const offline = /failed to fetch|network|load failed/i.test(message);
  return (
    <div className="rounded-xl border border-[#efd9b4] bg-amber-soft p-4 text-[15px] text-[#7a4d0c]">
      {offline
        ? "The local Cognimemory computer is not reachable. Check that the backend is running on this computer."
        : `Could not load this data: ${message}`}
    </div>
  );
}
