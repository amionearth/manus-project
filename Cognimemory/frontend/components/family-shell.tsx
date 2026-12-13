"use client";

import { useQuery } from "@tanstack/react-query";
import { BookHeart, CalendarClock, HeartHandshake, Images, MessageCircle, Sparkles, Users } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { api, type User } from "@/lib/api";
import { AssistantDock } from "@/components/conversation";
import { NotificationBell } from "@/components/notifications";

const NAV = [
  { href: "/portal", label: "Family home", icon: HeartHandshake },
  { href: "/portal/assistant", label: "Talk to the assistant", icon: Sparkles },
  { href: "/portal/memories", label: "Memories", icon: BookHeart },
  { href: "/portal/photos", label: "Photos", icon: Images },
  { href: "/portal/reminders", label: "Reminders", icon: CalendarClock },
  { href: "/portal/people", label: "People", icon: Users },
  { href: "/portal/messages", label: "Messages", icon: MessageCircle },
];

export function FamilyShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/api/auth/me"), retry: false });

  useEffect(() => {
    if (me.data && me.data.role !== "family" && me.data.role !== "readonly") {
      router.replace("/overview");
    }
  }, [me.data, router]);

  return (
    <div className="min-h-screen bg-paper">
      <header className="sticky top-0 z-30 border-b border-line bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1100px] flex-wrap items-center gap-3 px-4 py-3">
          <Link href="/portal" className="mr-2 flex items-center gap-2">
            <span className="grid h-10 w-10 place-items-center rounded-xl bg-teal text-white">
              <HeartHandshake size={22} />
            </span>
            <span>
              <span className="block text-lg font-semibold leading-tight">Cognimemory</span>
              <span className="block text-[12px] text-ink/50">Family &amp; caregiver portal</span>
            </span>
          </Link>
          <nav className="flex flex-1 flex-wrap items-center gap-1">
            {NAV.map(({ href, label, icon: Icon }) => (
              <Link
                key={href}
                href={href}
                className={`flex items-center gap-2 rounded-lg px-3 py-2 text-[15px] ${
                  pathname === href ? "bg-teal/10 font-medium text-teal" : "hover:bg-paper"
                }`}
              >
                <Icon size={17} /> {label}
              </Link>
            ))}
          </nav>
          <NotificationBell />
          <Link href="/portal/settings" className="btn !min-h-10 !py-2">
            {me.data?.display_name ?? me.data?.username ?? "Sign in"}
          </Link>
        </div>
      </header>
      <main className="mx-auto max-w-[1100px] px-4 py-8">{children}</main>
      <AssistantDock />
    </div>
  );
}
