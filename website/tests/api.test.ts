import { describe, expect, it } from "vitest";
import documents from "../content/documents.json";
import qa from "../content/questions.json";
import results from "../content/results.json";
import { answer, LIMITS, NOT_IN_DEMO } from "../worker/api";
import worker from "../worker/index";

const url = (path: string) => `https://example.test${path}`;
/** No model, no counter: everything recorded has to work without them. */
const env = { ASSETS: { fetch: async () => new Response("file") } };
const get = (path: string, init?: RequestInit) => answer(new Request(url(path), init), env);
const post = (body: string, headers: Record<string, string> = { "content-type": "application/json" }) =>
  answer(new Request(url("/api/ask"), { method: "POST", body, headers }), env);
const ask = async (question: unknown) => (await post(JSON.stringify({ question }))).json() as Promise<Record<string, any>>;

describe("what can be read", () => {
  it("says whether the live models are available", async () => {
    expect(await (await get("/api/health")).json()).toEqual({ status: "ok", recorded: true, live: false });
  });

  it("lists the 12 documents without their fields", async () => {
    const list = (await (await get("/api/documents")).json()) as any[];
    expect(list).toHaveLength(12);
    expect(list.every((d) => typeof d.fields === "number")).toBe(true);
    expect(list.filter((d) => d.outcome === "approved_wrong")).toHaveLength(3);
  });

  it("returns each document exactly as recorded", async () => {
    for (const d of documents) expect(await (await get(`/api/documents/${d.slug}`)).json()).toEqual(d);
  });

  it("lists the questions without their answers", async () => {
    const list = (await (await get("/api/questions")).json()) as any[];
    expect(list).toHaveLength(36);
    expect(Object.keys(list[0])).toEqual(["id", "question", "refused"]);
  });

  it("returns the recorded results", async () => {
    expect(await (await get("/api/metrics")).json()).toEqual(results);
  });
});

describe("asking", () => {
  it("finds every recorded question, whatever its capitals, spacing and question mark", async () => {
    for (const q of qa.questions) {
      const found = await ask(`  ${q.question.toUpperCase().replace("?", "")}  `);
      expect(found).toMatchObject({ found: true, id: q.id, answer: q.answer });
      expect(found.excerpts).toHaveLength(4);
      expect(found.excerpts.every((e: any) => e.text.length && e.title)).toBe(true);
    }
  });

  it("never makes up an answer to anything else", async () => {
    for (const q of ["Is my loan approved?", "How often must a bank refresh KYC", "__proto__", "constructor", "<script>alert(1)</script>"]) {
      expect(await ask(q)).toEqual({ found: false, message: NOT_IN_DEMO });
    }
  });

  it("keeps a recorded refusal apart from a question that is not here", async () => {
    const refusal = await ask("What is the capital of France?");
    expect(refusal).toMatchObject({ found: true, refused: true, refused_by: "threshold" });
    expect(JSON.stringify(refusal)).not.toContain(NOT_IN_DEMO);
  });

  it("is not kept by a browser or a cache", async () => {
    expect((await post('{"question":"x"}')).headers.get("cache-control")).toBe("no-store");
  });
});

describe("what is refused", () => {
  it.each([
    ["not JSON", "{", 400], ["no question", "{}", 400], ["null", "null", 400], ["an empty question", '{"question":"  "}', 400],
    ["a number", '{"question":5}', 400], ["a list", '{"question":["a"]}', 400],
    ["a long question", JSON.stringify({ question: "a".repeat(LIMITS.question + 1) }), 400],
    ["a long body", JSON.stringify({ question: "a".repeat(LIMITS.body) }), 413],
  ])("%s", async (_, body, status) => {
    const response = await post(body);
    expect(response.status).toBe(status);
    expect(Object.keys((await response.json()) as object)).toEqual(["error"]);
  });

  it("a long body that does not say how long it is", async () => {
    let sent = 0;
    const body = new ReadableStream({ pull(c) { sent += 1; c.enqueue(new Uint8Array(500)); } });
    const request = new Request(url("/api/ask"), { method: "POST", body, headers: { "content-type": "application/json" }, duplex: "half" } as RequestInit);
    expect((await answer(request, env)).status).toBe(413);
    expect(sent).toBeLessThan(8);
  });

  it("anything that is not JSON", async () => {
    expect((await post("question=x", { "content-type": "application/x-www-form-urlencoded" })).status).toBe(415);
  });

  it("every way of writing", async () => {
    for (const path of ["/api/health", "/api/documents", "/api/documents/loan-1", "/api/questions", "/api/metrics"]) {
      for (const method of ["POST", "PUT", "PATCH", "DELETE"]) expect((await get(path, { method })).status).toBe(405);
    }
    for (const method of ["GET", "PUT", "DELETE"]) expect((await get("/api/ask", { method })).status).toBe(405);
  });

  it.each(["/api/", "/api/nope", "/api/__proto__", "/api/constructor", "/api/documents/", "/api/documents/loan-99",
    "/api/documents/LOAN-1", "/api/documents/kyc_aadhaar_001", "/api/documents/..%2F..%2Fpublish.json", "/api/documents/loan-1/x"])(
    "%s, which does not exist", async (path) => {
      expect((await get(path)).status).toBe(404);
    });

  it("an address that is too long", async () => {
    expect((await get(`/api/${"a".repeat(LIMITS.path)}`)).status).toBe(414);
  });
});

describe("the Worker", () => {
  const env = { ASSETS: { fetch: async () => new Response("a file") } };
  it("answers /api/ itself, and leaves everything else to the files", async () => {
    expect(await (await worker.fetch(new Request(url("/results")), env)).text()).toBe("a file");
    expect((await worker.fetch(new Request(url("/api/health")), env)).headers.get("content-type")).toContain("application/json");
  });

  it("sends safe headers, and an empty body for HEAD", async () => {
    const response = await get("/api/documents", { method: "HEAD" });
    expect(response.status).toBe(200);
    expect(await response.text()).toBe("");
    expect(response.headers.get("x-content-type-options")).toBe("nosniff");
    expect(response.headers.get("access-control-allow-origin")).toBeNull();
    expect(response.headers.get("set-cookie")).toBeNull();
  });
});
