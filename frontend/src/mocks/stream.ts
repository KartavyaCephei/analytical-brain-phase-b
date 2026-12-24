/** A made-up progress stream (step 13): one JSON object per line. Also for tests. */
import { HttpResponse } from "msw";

/** `gap`: ms between two lines. `broken`: the connection ends without a word after the last line. */
export function ndjson(lines: object[], { gap = 0, broken = false }: { gap?: number; broken?: boolean } = {}) {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    async start(out) {
      for (const line of lines) {
        if (gap) await new Promise((next) => setTimeout(next, gap));
        out.enqueue(encoder.encode(JSON.stringify(line) + "\n"));
      }
      if (!broken) {
        out.close();
        return;
      }
      await new Promise((next) => setTimeout(next, 30)); // the lines above arrive first
      out.error(new Error("connection lost"));
    },
  });
  return new HttpResponse(body, { headers: { "Content-Type": "application/x-ndjson" } });
}
