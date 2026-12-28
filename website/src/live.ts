import { useRef, useState } from "react";
// Only these two parts, so that the rest of the settings stay out of the browser's script.
import { limits, models } from "../live/settings.json";
import type { LiveAnswer, LivePage } from "../worker/live";

export { limits };
export const model = models.answer;
export const search = models.search;

export type NotLive = { live: false; message: string };
export type LiveState<T> = { state: "idle" } | { state: "loading" } | { state: "ready"; data: T } | { state: "none"; message: string };

const NO_REPLY = "The live model could not be reached.";

/** Asks for something live. Whatever goes wrong comes back as a plain sentence, never as an error. */
async function send<T extends { live: true }>(path: string, body: unknown): Promise<T | NotLive> {
  try {
    const response = await fetch(path, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
      signal: AbortSignal.timeout((limits.seconds + 5) * 1000),
    });
    const said = (await response.json()) as T | { live?: false; message?: string; error?: string };
    if (said.live) return said;
    return { live: false, message: ("message" in said && said.message) || ("error" in said && said.error) || NO_REPLY };
  } catch {
    return { live: false, message: NO_REPLY };
  }
}
export const askLive = (question: string) => send<LiveAnswer>("/api/live/ask", { question });
export const readPage = (slug: string) => send<LivePage>("/api/live/page", { slug });

/** One live reading, and what became of it. */
export function useReading(slug: string): [LiveState<LivePage>, () => void] {
  const [reading, setReading] = useState<LiveState<LivePage>>({ state: "idle" });
  const busy = useRef(false);
  const read = async () => {
    if (busy.current) return;
    busy.current = true;
    setReading({ state: "loading" });
    const said = await readPage(slug);
    setReading(said.live ? { state: "ready", data: said } : { state: "none", message: said.message });
    busy.current = false;
  };
  return [reading, () => void read()];
}
