"use client";

import { useQuery } from "@tanstack/react-query";
import {
  BookHeart, Camera, Ear, HeartHandshake, Images, LayoutDashboard, ListChecks,
  Menu, MessageCircle, Search, Settings, Sparkles, Users, Wifi, X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, type User } from "@/lib/api";
import { useLiveUpdates } from "@/components/live";
import { AssistantDock } from "@/components/conversation";
import { NotificationBell } from "@/components/notifications";
import { ModeProvider, useMode } from "@/components/mode";

const DEMO_USERS = ["lakshmi", "anu", "rahul", "meera"];

const SIMPLE_NAV = [
  { href: "/ask", label: "Chat", icon: Sparkles },
  { href: "/timeline", label: "Memories", icon: BookHeart },
  { href: "/tasks", label: "Schedule", icon: ListChecks },
  { href: "/photos", label: "Photos", icon: Images },
  { href: "/audio", label: "Audio", icon: Ear },
  { href: "/people", label: "People", icon: Users },
];

const EXPERT_NAV = [
  { href: "/overview", label: "Overview", icon: LayoutDashboard },
  { href: "/ask", label: "Ask Memory", icon: Sparkles },
  { href: "/timeline", label: "Memory Timeline", icon: BookHeart },
  { href: "/people", label: "People", icon: Users },
  { href: "/photos", label: "Photos", icon: Images },
  { href: "/audio", label: "Audio", icon: Ear },
  { href: "/tasks", label: "Tasks & Reminders", icon: ListChecks },
  { href: "/family", label: "Family Messages", icon: MessageCircle },
  { href: "/daily", label: "Daily Memory Book", icon: BookHeart },
  { href: "/insights", label: "Insights", icon: Sparkles },
  { href: "/device", label: "Device & Models", icon: Wifi },
  { href: "/settings", label: "Privacy & Settings", icon: Settings },
];

function ExpertToggle() {
  const { expert, setExpert } = useMode();
  return (
    <button
      type="button"
      onClick={() => setExpert(!expert)}
      className="flex items-center gap-2 rounded-xl border border-line bg-white px-3 py-2 text-[14px]"
      aria-pressed={expert}
      title={expert ? "Back to the simple view" : "Show advanced tools"}
    >
      <span
        className={`relative h-5 w-9 rounded-full transition-colors ${expert ? "bg-teal" : "bg-ink/20"}`}
        aria-hidden
      >
        <span
          className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${expert ? "left-[18px]" : "left-0.5"}`}
        />
      </span>
      Expert Mode
    </button>
  );
}

function ShellBody({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const { expert } = useMode();
  useLiveUpdates();
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => api<{ background_paused: boolean; modules: Record<string, boolean> }>("/api/health"),
    refetchInterval: 20_000,
  });
  const me = useQuery({
    queryKey: ["me"],
    queryFn: () => api<User>("/api/auth/me"),
    retry: false,
  });

  useEffect(() => {
    if (me.data && (me.data.role === "family" || me.data.role === "readonly")) {
      router.replace("/portal");
    }
  }, [me.data, router]);

  const aiOnline = health.data?.modules ? Object.values(health.data.modules).some(Boolean) : false;
  const nav = expert ? EXPERT_NAV : SIMPLE_NAV;

  return (
    <div className="min-h-screen lg:flex lg:items-start">
      <aside
        className={`fixed inset-y-0 left-0 z-40 w-[280px] overflow-y-auto bg-[#16302f] p-3 transition-transform lg:sticky lg:top-0 lg:h-screen lg:shrink-0 lg:translate-x-0 ${
          open ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex items-center justify-between px-3 py-4">
          <div>
            <p className="text-2xl font-semibold text-white">Cognimemory</p>
            <p className="text-sm text-[#a8c3bc]">{expert ? "advanced tools" : "your memory companion"}</p>
          </div>
          <button className="text-white lg:hidden" onClick={() => setOpen(false)} aria-label="Close menu">
            <X />
          </button>
        </div>
        <nav className="mt-2 space-y-1">
          {nav.map(({ href, label, icon: Icon }) => (
            <Link key={href} href={href} className="nav-item" data-active={pathname === href}
              onClick={() => setOpen(false)}>
              <Icon size={20} /> {label}
            </Link>
          ))}
        </nav>
        {expert ? (
          <div className="mt-6 rounded-xl bg-[#224240] p-4">
            <p className="text-sm text-[#a8c3bc]">For the person you care for</p>
            <Link href="/patient" className="btn btn-primary mt-3 w-full">
              Open patient mode
            </Link>
          </div>
        ) : (
          <div className="mt-6 rounded-xl bg-[#224240] p-4">
            <p className="text-sm text-[#a8c3bc]">Turn on Expert Mode at the top right for settings, models and the full timeline.</p>
          </div>
        )}
      </aside>

      <div className="min-w-0 flex-1">
        <header className="sticky top-0 z-30 flex min-h-[72px] items-center gap-3 border-b border-line bg-paper/95 px-4 backdrop-blur lg:px-8">
          <button className="btn lg:hidden" onClick={() => setOpen(true)} aria-label="Open menu">
            <Menu />
          </button>
          {expert ? (
            <div className="hidden min-w-[220px] flex-1 items-center gap-2 rounded-xl border border-line bg-white px-4 md:flex">
              <Search size={18} className="text-muted" />
              <input aria-label="Search memories" placeholder="Search memories, people, events"
                className="h-11 w-full bg-transparent outline-none" />
            </div>
          ) : <div className="flex-1" />}
          <div className="ml-auto flex items-center gap-2">
            {expert ? (
              <span className="badge hidden sm:inline-flex" title="Phone capture">
                <Camera size={15} /> Phone ready
              </span>
            ) : null}
            <span className={`badge ${aiOnline ? "" : "bg-amber-soft text-[#8a5a12]"}`}
              title="Local AI status">
              <Wifi size={15} /> {health.isLoading ? "Checking AI…" : aiOnline ? "Local AI ready" : "AI offline"}
            </span>
            <NotificationBell />
            <ExpertToggle />
            <Link href={expert ? "/settings" : "/people"} className="btn !min-h-11 !px-3">
              <HeartHandshake size={19} />
              <span className="hidden md:inline">{me.data?.display_name ?? me.data?.username ?? "Sign in"}</span>
            </Link>
          </div>
        </header>
        <main className="mx-auto max-w-[1200px] px-4 py-8 lg:px-8">
          {DEMO_USERS.includes(me.data?.username ?? "") ? (
            <div className="mb-6 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
              <strong>Demo household.</strong> Lakshmi, Anu, Rahul and Meera are fictional people.
              Everything here is sample data and can be rebuilt from Privacy &amp; Settings.
            </div>
          ) : null}
          {children}
        </main>
        <AssistantDock />
      </div>
    </div>
  );
}

export function Shell({ children }: { children: React.ReactNode }) {
  return (
    <ModeProvider>
      <ShellBody>{children}</ShellBody>
    </ModeProvider>
  );
}
