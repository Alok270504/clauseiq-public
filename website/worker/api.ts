/**
 * The API behind the public site. Most of it only looks up recorded results. The two addresses
 * under /api/live/ call a model that Cloudflare runs, within limits. There are no uploads and no
 * sign-in, and nothing a visitor sends is stored or logged.
 */
import documents from "../content/documents.json";
import qa from "../content/questions.json";
import results from "../content/results.json";
import settings from "../live/settings.json";
import { answerLive, counted, type Env, pageFields, type Reason, readLive } from "./live";

/** Every limit on what a visitor may send. */
export const LIMITS = { path: 100, body: 1024, question: settings.limits.question_characters } as const;
export const NOT_IN_DEMO = "Not in this demo.";

type Json = Record<string, unknown> | unknown[];

const reply = (data: Json, status = 200, headers: Record<string, string> = {}): Response =>
  new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": status === 200 ? "public, max-age=300" : "no-store",
      "x-content-type-options": "nosniff",
      "content-security-policy": "default-src 'none'; frame-ancestors 'none'",
      "referrer-policy": "no-referrer",
      ...headers,
    },
  });
const refuse = (status: number, error: string, headers?: Record<string, string>): Response =>
  reply({ error }, status, headers);

/** Case, spacing and a question mark must not decide whether a recorded question is found. */
export const normalise = (text: string): string =>
  text.toLowerCase().replaceAll("?", " ").split(/\s+/).filter(Boolean).join(" ");

const byQuestion = new Map(qa.questions.map((q) => [normalise(q.question), q]));
const bySlug = new Map(documents.map((d) => [d.slug, d]));
const excerpts = qa.excerpts as Record<string, { title: string; topic: string; text: string[] }>;

const summaries = documents.map(({ fields, ...d }) => ({
  ...d,
  fields: fields.length,
  wrong_fields: fields.filter((f) => !f.correct).length,
}));
const questions = qa.questions.map(({ id, question, refused }) => ({ id, question, refused }));

/** One text value from a small JSON body, or the reason it was refused. */
async function readOne(request: Request, name: "question" | "slug"): Promise<string | Response> {
  if (!/^application\/json\b/i.test(request.headers.get("content-type") ?? "")) {
    return refuse(415, `Send the ${name} as JSON.`);
  }
  if (Number(request.headers.get("content-length") ?? 0) > LIMITS.body) return refuse(413, "That is too long.");
  const body = await readAtMost(request, LIMITS.body);
  if (body === null) return refuse(413, "That is too long.");
  let value: unknown;
  try {
    value = (JSON.parse(body) as Record<string, unknown> | null)?.[name];
  } catch {
    return refuse(400, "That is not valid JSON.");
  }
  if (typeof value !== "string" || !value.trim()) return refuse(400, `Send a ${name}.`);
  if (value.length > LIMITS.question) return refuse(400, `Keep it under ${LIMITS.question} characters.`);
  return value;
}

async function ask(request: Request): Promise<Response> {
  const question = await readOne(request, "question");
  if (question instanceof Response) return question;
  const found = byQuestion.get(normalise(question));
  // Not the same as the system's own refusal, which is a recorded answer.
  if (!found) return reply({ found: false, message: NOT_IN_DEMO }, 200, { "cache-control": "no-store" });
  return reply(
    { found: true, ...found, excerpts: found.excerpts.map((e) => ({ ...e, ...excerpts[e.id] })) },
    200,
    { "cache-control": "no-store" },
  );
}

/** What a visitor is told when there is no live result. The page shows the recorded ones instead. */
export const WHY_NOT: Record<Reason, [number, string]> = {
  daily_cap: [429, "The live models have reached today’s limit. It starts again at midnight UTC, 5:30 am in India."],
  visitor_day: [429, "You have reached your limit of live requests for today. It starts again at midnight UTC, 5:30 am in India."],
  visitor_minute: [429, "That was a lot of requests in one minute. Wait a moment, then try again."],
  failed: [503, "The live model did not give a usable reply."],
  off: [503, "The live models are not available at the moment."],
};
const NO_STORE = { "cache-control": "no-store" };

/** Only this site's own pages may spend its units, so another website cannot use the models. */
const fromThisSite = (request: Request): boolean => request.headers.get("origin") === new URL(request.url).origin;

async function live(request: Request, env: Env, what: "ask" | "page"): Promise<Response> {
  if (!fromThisSite(request)) return refuse(403, "Use the page on this site.");
  const sent = await readOne(request, what === "ask" ? "question" : "slug");
  if (sent instanceof Response) return sent;
  if (what === "page" && !(bySlug.has(sent) && Object.keys(pageFields(sent)).length)) return refuse(404, "There is no such sample.");
  const result = what === "ask"
    ? await counted(request, env, "question", (spent) => answerLive(sent, env, spent))
    : await counted(request, env, "page", (spent) => readLive(sent, request, env, spent));
  if (result.live) return reply(result, 200, NO_STORE);
  const [status, message] = WHY_NOT[result.reason];
  return reply({ live: false, reason: result.reason, message }, status, NO_STORE);
}

/** Reads a body, but stops as soon as it is over the limit, whatever its length header said. */
async function readAtMost(request: Request, limit: number): Promise<string | null> {
  if (!request.body) return "";
  const reader = request.body.getReader();
  const decoder = new TextDecoder();
  let size = 0;
  let text = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return text + decoder.decode();
    size += value.byteLength;
    if (size > limit) {
      await reader.cancel();
      return null;
    }
    text += decoder.decode(value, { stream: true });
  }
}

export function route(request: Request, env: Env): Response | Promise<Response> {
  const { pathname } = new URL(request.url);
  if (pathname.length > LIMITS.path) return refuse(414, "That address is too long.");
  if (pathname === "/api/ask") {
    return request.method === "POST" ? ask(request) : refuse(405, "Use POST.", { allow: "POST" });
  }
  if (pathname === "/api/live/ask" || pathname === "/api/live/page") {
    return request.method === "POST" ? live(request, env, pathname === "/api/live/ask" ? "ask" : "page") : refuse(405, "Use POST.", { allow: "POST" });
  }
  const one = /^\/api\/documents\/([a-z]+-\d{1,2})$/.exec(pathname);
  const lists: Record<string, Json> = {
    "/api/health": { status: "ok", recorded: true, live: Boolean(env.AI && env.LEDGER && env.VISITOR_KEY) },
    "/api/documents": summaries,
    "/api/questions": questions,
    "/api/metrics": results,
  };
  const found = one ? bySlug.get(one[1]!) : Object.hasOwn(lists, pathname) ? lists[pathname] : undefined;
  if (!found) return refuse(404, "There is nothing at this address.");
  if (request.method !== "GET" && request.method !== "HEAD") return refuse(405, "Use GET.", { allow: "GET, HEAD" });
  return reply(found);
}

/** Answers one request for /api/. Whatever goes wrong inside, a visitor sees a plain sentence. */
export async function answer(request: Request, env: Env): Promise<Response> {
  try {
    const response = await route(request, env);
    return request.method === "HEAD" ? new Response(null, response) : response;
  } catch {
    return refuse(500, "Something went wrong.");
  }
}
