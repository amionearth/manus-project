"use client";

import { Bell, BellRing } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { notifications, type NotificationItem } from "@/lib/api";

const SEEN_KEY = "cm_seen_notifications";

export function NotificationBell() {
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [toast, setToast] = useState<NotificationItem | null>(null);
  const [open, setOpen] = useState(false);
  const seen = useRef<Set<string>>(new Set());
  const first = useRef(true);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(SEEN_KEY);
      seen.current = new Set<string>(raw ? JSON.parse(raw) : []);
    } catch {
      seen.current = new Set();
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function poll() {
      try {
        const data = await notifications();
        if (cancelled) return;
        setItems(data.notifications);
        const fresh = data.notifications.filter((n) => !seen.current.has(n.delivery_id));
        if (fresh.length) {
          fresh.forEach((n) => seen.current.add(n.delivery_id));
          window.localStorage.setItem(SEEN_KEY, JSON.stringify([...seen.current].slice(-200)));
          const latest = fresh[0];
          setToast(latest);
          window.setTimeout(() => setToast(null), 15000);
          if (!first.current && typeof Notification !== "undefined" && Notification.permission === "granted") {
            new Notification("Cognimemory reminder", { body: latest.title, tag: latest.delivery_id });
          }
        }
        first.current = false;
      } catch {
        /* backend offline: try again next tick */
      }
    }
    void poll();
    const timer = window.setInterval(poll, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  const unread = items.filter((n) => !seen.current.has(n.delivery_id)).length;

  return (
    <div className="relative">
      <button
        className="btn !min-h-11 !px-3"
        aria-label="Reminder notifications"
        onClick={() => {
          setOpen((o) => !o);
          if (typeof Notification !== "undefined" && Notification.permission === "default") {
            void Notification.requestPermission();
          }
        }}
      >
        {items.length ? <BellRing size={19} /> : <Bell size={19} />}
        {unread > 0 ? (
          <span className="absolute -right-1 -top-1 grid h-5 w-5 place-items-center rounded-full bg-coral text-[11px] text-white">
            {unread}
          </span>
        ) : null}
      </button>
      {open ? (
        <div className="absolute right-0 top-14 z-50 w-[320px] rounded-xl border border-line bg-white p-3 shadow-xl">
          <p className="mb-2 text-[14px] font-semibold uppercase tracking-wide text-teal">Recent reminders</p>
          {items.length === 0 ? <p className="muted text-[14px]">Nothing has been delivered yet.</p> : null}
          <ul className="space-y-2">
            {items.slice(0, 8).map((n) => (
              <li key={n.delivery_id} className="rounded-lg bg-paper px-3 py-2">
                <Link href="/tasks" className="text-[15px] font-medium" onClick={() => setOpen(false)}>
                  {n.title}
                </Link>
                <p className="text-[12px] text-ink/50">
                  {new Date(n.delivered_at).toLocaleString([], { hour: "2-digit", minute: "2-digit" })}
                </p>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {toast ? (
        <div className="fixed right-6 top-24 z-[60] w-[320px] rounded-xl border border-amber-300 bg-amber-50 p-4 shadow-xl">
          <p className="flex items-center gap-2 text-[13px] font-semibold uppercase tracking-wide text-[#7a4d0c]">
            <BellRing size={15} /> Reminder
          </p>
          <p className="mt-1 text-lg font-medium text-[#4a3308]">{toast.title}</p>
          <Link href="/tasks" className="mt-2 inline-block text-[14px] text-teal underline">
            Open Tasks &amp; Reminders
          </Link>
        </div>
      ) : null}
    </div>
  );
}
