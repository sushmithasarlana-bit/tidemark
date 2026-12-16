import { q } from "@/lib/db";
export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** Server-sent events. Emits a "tick" when the engine writes something new; the client then refreshes its server components. */
export async function GET(req: Request) {
  const enc = new TextEncoder();
  let last = "";
  const stream = new ReadableStream({
    async start(controller) {
      const send = (ev: string, data: string) => controller.enqueue(enc.encode(`event: ${ev}\ndata: ${data}\n\n`));
      const check = async () => {
        try {
          const [r] = await q(`SELECT (SELECT max(ts) FROM portfolio_snaps) AS a, (SELECT max(id) FROM trades) AS b, (SELECT max(closed_at) FROM trades) AS c, (SELECT max(id) FROM risk_events) AS d, (SELECT max(id) FROM rule_amendments) AS e`);
          const sig = JSON.stringify(r);
          if (sig !== last) { if (last) send("tick", sig); last = sig; }
          else send("ping", String(Date.now()));
        } catch { send("ping", "db-unavailable"); }
      };
      await check();
      const iv = setInterval(check, 5000);
      const stop = () => { clearInterval(iv); try { controller.close(); } catch {} };
      req.signal.addEventListener("abort", stop);
      setTimeout(stop, 55_000);
    },
  });
  return new Response(stream, { headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-cache, no-transform", Connection: "keep-alive" } });
}
