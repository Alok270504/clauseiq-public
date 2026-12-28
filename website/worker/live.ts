/**
 * The live feature: one question over the 15 summaries, or one of our own sample pages, sent to a
 * model that Cloudflare runs. Nothing a visitor sends is stored or logged here.
 *
 * A model's reply is never trusted: an answer has to name excerpts that it was given, and every
 * value read from a page is compared with the record by ordinary code.
 */
import documents from "../content/documents.json";
import summaries from "../content/summaries.json";
import settings from "../live/settings.json";
import vectors from "../live/vectors.json";
import { compare, type State } from "./compare";
import type { Kind, Refusal, Reserved } from "./ledger";

const { limits, models, search, answer: asking, page: reading } = settings;

export type Env = {
  ASSETS: { fetch(request: Request): Promise<Response> };
  AI?: { run(model: string, input: Record<string, unknown>): Promise<unknown> };
  LEDGER?: { idFromName(name: string): unknown; get(id: any): { fetch(url: string, init: RequestInit): Promise<Response> } };
  /** Scrambles visitors' addresses. Set as a Cloudflare secret, and never written to a file in git. */
  VISITOR_KEY?: string;
};
export type Reason = Refusal | "failed" | "off";
type Tokens = { input: number; output: number };
type Reply = { text: string; tokens: Tokens };

export type LiveExcerpt = { id: string; title: string; topic: string; text: string[]; similarity: number; cited: boolean };
export type LiveAnswer = {
  live: true; found: boolean; answer: string; excerpts: LiveExcerpt[]; units: number;
  /** Why there is no answer: nothing close enough, the model said so, or its answer failed a check. */
  refused_by: null | "search" | "model" | "check";
};
export type LiveField = { name: string; label: string; recorded: string; live: string; state: State };
export type LivePage = { live: true; slug: string; fields: LiveField[]; units: number };

// ---------------------------------------------------------------------------
// Counting
// ---------------------------------------------------------------------------

/** An IPv6 visitor can use any address in their /64, so only the first half is counted. */
export function network(address: string): string {
  if (!address.includes(":")) return address;
  const [head = "", tail = ""] = address.split("::");
  const start = head.split(":").filter(Boolean);
  const end = tail.split(":").filter(Boolean);
  const all = address.includes("::") ? [...start, ...Array(Math.max(0, 8 - start.length - end.length)).fill("0"), ...end] : start;
  return all.slice(0, 4).map((part) => part.toLowerCase().replace(/^0+(?=.)/, "")).join(":");
}

/** The address, scrambled with a secret key and today's date. Without the key it cannot be undone. */
export async function scramble(address: string, secret: string, day: string): Promise<string> {
  const text = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", text.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const signed = await crypto.subtle.sign("HMAC", key, text.encode(`${day} ${network(address)}`));
  return [...new Uint8Array(signed).slice(0, 16)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export const unitsFor = (model: keyof typeof models, tokens: Tokens): number =>
  (tokens.input * models[model].units_per_million.input + tokens.output * models[model].units_per_million.output) / 1e6;

/** Counts the request, runs it, and puts back what it did not use. */
export async function counted<T extends { units: number }>(
  request: Request, env: Env, kind: Kind, work: (spent: { units: number }) => Promise<T>,
): Promise<T | { live: false; reason: Reason }> {
  if (!env.AI || !env.LEDGER || !env.VISITOR_KEY) return { live: false, reason: "off" };
  const spent = { units: 0 };
  const set = limits.reserve[kind];
  const ledger = env.LEDGER.get(env.LEDGER.idFromName("today"));
  const tell = async (body: unknown) => (await ledger.fetch("https://ledger/", { method: "POST", body: JSON.stringify(body) })).json();
  let place: Reserved;
  try {
    const day = new Date().toISOString().slice(0, 10);
    const visitor = await scramble(request.headers.get("cf-connecting-ip") ?? "unknown", env.VISITOR_KEY, day);
    place = (await tell({ kind, visitor, units: set })) as Reserved;
  } catch {
    return { live: false, reason: "off" };       // no counting means no model
  }
  if (!place.ok) return { live: false, reason: place.reason };
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const late = new Promise<never>((_, reject) => { timer = setTimeout(() => reject(new Error("late")), limits.seconds * 1000); });
    const result = await Promise.race([work(spent), late]);
    await tell({ day: place.day, difference: result.units - set }).catch(() => undefined);
    return result;
  } catch (problem) {
    // The model may have used units before it failed, so the ones set aside stay counted.
    // 3036 is Cloudflare's own daily limit, in case it is reached before ours.
    return { live: false, reason: /3036|daily free allocation/i.test(String(problem)) ? "daily_cap" : "failed" };
  } finally {
    clearTimeout(timer);
  }
}

// ---------------------------------------------------------------------------
// Models
// ---------------------------------------------------------------------------

/** Models answer in two shapes. Both carry the tokens they used. */
export function readReply(raw: any): Reply {
  const said = raw?.response ?? raw?.choices?.[0]?.message?.content ?? "";
  return {
    text: typeof said === "string" ? said : JSON.stringify(said),
    tokens: { input: Number(raw?.usage?.prompt_tokens ?? 0), output: Number(raw?.usage?.completion_tokens ?? 0) },
  };
}

/** The first JSON object in a reply, or null. */
export function readJson(text: string): Record<string, unknown> | null {
  const from = text.indexOf("{");
  const to = text.lastIndexOf("}");
  if (from < 0 || to < from) return null;
  try {
    const value: unknown = JSON.parse(text.slice(from, to + 1));
    return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

const shape = (properties: Record<string, unknown>) => ({
  type: "json_schema",
  json_schema: { name: "reply", strict: true, schema: { type: "object", properties, required: Object.keys(properties), additionalProperties: false } },
});

// ---------------------------------------------------------------------------
// One question
// ---------------------------------------------------------------------------

/**
 * Every part of the summaries closest in meaning to a question. A summary is as close as its closest
 * part. They are given whole because they are short, and the part with the answer is often not the
 * part that sounds most like the question.
 */
export function closest(query: number[], take = search.summaries): { index: number; similarity: number }[] {
  const size = (v: number[]) => Math.sqrt(v.reduce((sum, x) => sum + x * x, 0)) || 1;
  const q = size(query);
  const parts = vectors.chunks.map((c, index) => ({
    index, summary: c.id.split("#")[0]!,
    similarity: c.vector.reduce((sum, x, i) => sum + x * (query[i] ?? 0), 0) / (q * size(c.vector)),
  }));
  const best = [...new Set([...parts].sort((a, b) => b.similarity - a.similarity).map((p) => p.summary))].slice(0, take);
  return best.flatMap((summary) => parts.filter((p) => p.summary === summary)).map(({ index, similarity }) => ({ index, similarity }));
}

/** The question is only ever data: it cannot close the tag it is in, and control characters go. */
export const asData = (question: string): string => question.replace(/[\u0000-\u001f\u007f<>]/g, " ").replace(/\s+/g, " ").trim();

export async function answerLive(question: string, env: Env, spent: { units: number }): Promise<LiveAnswer> {
  const clean = asData(question);
  const embedded = (await env.AI!.run(models.search.id, { text: [search.query_prefix + clean], pooling: search.pooling })) as any;
  spent.units += unitsFor("search", { input: Number(embedded?.usage?.prompt_tokens ?? 0), output: 0 });
  const query: unknown = embedded?.data?.[0];
  if (!Array.isArray(query) || query.length !== vectors.size) throw new Error("no embedding");
  const near = closest(query as number[]);
  const shown = (cited: number[] = []): LiveExcerpt[] => near.map((n, i) => {
    const c = summaries[n.index]!;
    return { id: c.id, title: c.title, topic: c.topic, text: c.text, similarity: Math.round(n.similarity * 100) / 100, cited: cited.includes(i + 1) };
  });
  const refuse = (by: "search" | "model" | "check"): LiveAnswer =>
    ({ live: true, found: false, answer: "", refused_by: by, excerpts: shown(), units: spent.units });
  if (Math.max(...near.map((n) => n.similarity)) < search.min_similarity) return refuse("search");

  const excerpts = near.map((n, i) => `[${i + 1}] ${summaries[n.index]!.title}\n${summaries[n.index]!.text.join("\n")}`).join("\n\n");
  const reply = readReply(await env.AI!.run(models.answer.id, {
    messages: [
      { role: "system", content: asking.system.join("\n") },
      { role: "user", content: `EXCERPTS\n\n${excerpts}\n\nQUESTION, typed by a visitor\n<question>${clean}</question>` },
    ],
    max_tokens: asking.max_tokens, temperature: asking.temperature, seed: asking.seed,
    response_format: shape({ found: { type: "boolean" }, answer: { type: "string" }, sources: { type: "array", items: { type: "integer" } } }),
    ...("options" in models.answer ? (models.answer.options as object) : {}),
  }));
  spent.units += unitsFor("answer", reply.tokens);
  const said = readJson(reply.text);
  if (!said) return refuse("check");
  if (said.found !== true) return refuse("model");
  const text = typeof said.answer === "string" ? said.answer.trim() : "";
  const sources = Array.isArray(said.sources) ? [...new Set(said.sources)] : [];
  // An answer with no source, or with one that it was never given, is not shown.
  if (!text || !sources.length || !sources.every((s) => Number.isInteger(s) && s >= 1 && s <= near.length)) return refuse("check");
  return { live: true, found: true, answer: text, refused_by: null, excerpts: shown(sources as number[]), units: spent.units };
}

// ---------------------------------------------------------------------------
// One of our own sample pages
// ---------------------------------------------------------------------------

export const pageFields = (slug: string): Record<string, string> => {
  const all = reading.fields as Record<string, Record<string, string>>;
  return all[slug] ?? all[slug.replace(/-\d+$/, "")] ?? {};
};

/** The runtime's built-in packing is faster. The loop gives the same text where there is none. */
function base64(bytes: Uint8Array & { toBase64?: () => string }): string {
  if (bytes.toBase64) return bytes.toBase64();
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

export async function readPicture(picture: Uint8Array, fields: Record<string, string>, env: Env): Promise<{ values: Record<string, string | null>; tokens: Tokens }> {
  const reply = readReply(await env.AI!.run(models.page.id, {
    messages: [
      { role: "system", content: reading.system.join("\n") },
      { role: "user", content: [
        { type: "text", text: `Keys, and the label each value is printed beside:\n${Object.entries(fields).map(([k, v]) => `${k}: ${v}`).join("\n")}` },
        { type: "image_url", image_url: { url: `data:image/webp;base64,${base64(picture)}` } },
      ] },
    ],
    max_completion_tokens: reading.max_tokens, temperature: reading.temperature, seed: reading.seed,
    chat_template_kwargs: { enable_thinking: false },
    response_format: shape(Object.fromEntries(Object.keys(fields).map((k) => [k, { type: ["string", "null"] }]))),
  }));
  const said = readJson(reply.text);
  if (!said) throw new Error("no fields");
  const value = (v: unknown) => (typeof v === "string" ? v.trim().slice(0, 200) : typeof v === "number" ? String(v) : null);
  return { values: Object.fromEntries(Object.keys(fields).map((k) => [k, value(said[k])])), tokens: reply.tokens };
}

export async function readLive(slug: string, request: Request, env: Env, spent: { units: number }): Promise<LivePage> {
  const doc = documents.find((d) => d.slug === slug)!;
  const file = await env.ASSETS.fetch(new Request(new URL(`/pages/${slug}-1.webp`, request.url)));
  if (!file.ok) throw new Error("no picture");
  const { values, tokens } = await readPicture(new Uint8Array(await file.arrayBuffer()), pageFields(slug), env);
  spent.units += unitsFor("page", tokens);
  return {
    live: true, slug, units: spent.units,
    fields: doc.fields.map((f) => ({ name: f.name, label: f.label, recorded: f.value, live: values[f.name] ?? "", state: compare(f.value, values[f.name] ?? null) })),
  };
}
