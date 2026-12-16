"use client";
import { useEffect } from "react";
import { useRouter } from "next/navigation";
/** Subscribes to /api/stream (server-sent events); falls back to a timer if the stream drops. */
export default function LiveRefresh({ everyMs = 30000 }: { everyMs?: number }) {
  const router = useRouter();
  useEffect(() => {
    let es: EventSource | null = null; let timer: ReturnType<typeof setInterval>;
    const refresh = () => router.refresh();
    try { es = new EventSource("/api/stream"); es.addEventListener("tick", refresh); } catch {}
    timer = setInterval(refresh, everyMs);
    return () => { es?.close(); clearInterval(timer); };
  }, [router, everyMs]);
  return null;
}
