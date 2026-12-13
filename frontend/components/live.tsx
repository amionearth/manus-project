"use client";

import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";

type Tick = { events: number | string; latest: string | null; open_tasks: number };

/**
 * Subscribes to the backend SSE heartbeat (/api/stream). When the event count,
 * newest timestamp or open-task count changes, cached queries are invalidated so
 * every open page refreshes from the real API.
 */
export function useLiveUpdates() {
  const qc = useQueryClient();
  const last = useRef<string>("");

  useEffect(() => {
    const es = new EventSource("/api/stream");
    es.onmessage = (ev) => {
      try {
        const tick = JSON.parse(ev.data) as Tick;
        const key = `${tick.events}|${tick.latest}|${tick.open_tasks}`;
        if (last.current && last.current !== key) {
          qc.invalidateQueries({ queryKey: ["events"] });
          qc.invalidateQueries({ queryKey: ["event"] });
          qc.invalidateQueries({ queryKey: ["dashboard"] });
          qc.invalidateQueries({ queryKey: ["tasks"] });
          qc.invalidateQueries({ queryKey: ["sources"] });
          qc.invalidateQueries({ queryKey: ["people"] });
        }
        last.current = key;
      } catch {
        /* ignore malformed frames */
      }
    };
    es.onerror = () => {
      /* EventSource retries automatically; nothing to do */
    };
    return () => es.close();
  }, [qc]);
}
