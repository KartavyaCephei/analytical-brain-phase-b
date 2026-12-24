import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { november } from "../mocks/answers";
import { reply } from "../mocks/make";
import { ndjson } from "../mocks/stream";
import { server } from "../mocks/server";
import { api, ApiError, type StreamLine } from "./client";

const response = reply([november()]);
const accepted = { type: "accepted", turn_id: "T-1", conversation_id: "c" };
const done = { type: "done", response };

async function run(answer: () => Response) {
  let calls = 0;
  server.use(
    http.post("/api/ask/stream", () => {
      calls++;
      return answer();
    }),
  );
  const lines: StreamLine[] = [];
  const result = await api.ask({ question: "Q", session_id: "c" }, (l) => lines.push(l)).then(
    (r) => r,
    (e: unknown) => e,
  );
  return { result, lines, calls };
}

describe("PRG-1, PRG-6: the stream", () => {
  it("gives each line as it comes and returns the answer of `done`", async () => {
    const { result, lines } = await run(() => ndjson([accepted, { type: "checking", card: "a" }, done]));
    expect(result).toEqual(response);
    expect(lines.map((l) => l.type)).toEqual(["accepted", "checking"]);
  });

  it("reads lines that are cut anywhere, also inside a letter", async () => {
    const bytes = new TextEncoder().encode([{ type: "interpreted", card: "a", chips: ["Zürich €"] }, done].map((l) => JSON.stringify(l)).join("\n"));
    const { result, lines } = await run(
      () =>
        new HttpResponse(
          new ReadableStream<Uint8Array>({
            start(out) {
              for (let i = 0; i < bytes.length; i += 7) out.enqueue(bytes.slice(i, i + 7));
              out.close();
            },
          }),
        ),
    );
    expect(result).toEqual(response);
    expect(lines[0]).toMatchObject({ chips: ["Zürich €"] });
  });

  it("PRG-2: an error line and an error before the stream give their code", async () => {
    expect((await run(() => ndjson([accepted, { type: "error", code: "internal_error" }]))).result).toMatchObject({ code: "internal_error" });
    expect((await run(() => HttpResponse.json({ detail: "no_access" }, { status: 403 }))).result).toMatchObject({ status: 403, code: "no_access" });
  });

  it("a stream that breaks or ends without an answer is `stream_broken`, and the question is sent once", async () => {
    for (const broken of [true, false]) {
      const { result, calls } = await run(() => ndjson([accepted], { broken }));
      expect(result).toEqual(new ApiError(0, "stream_broken"));
      expect(calls).toBe(1);
    }
    expect((await run(() => new HttpResponse('{"type":"accep'))).result).toMatchObject({ code: "stream_broken" });
  });
});
