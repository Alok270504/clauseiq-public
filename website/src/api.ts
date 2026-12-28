import { useCallback, useEffect, useState } from "react";
import type { Answer } from "./types";

export type Loaded<T> = { state: "loading" } | { state: "error"; retry: () => void } | { state: "ready"; data: T };

const TIMEOUT = 10_000;

async function get<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, signal: AbortSignal.timeout(TIMEOUT) });
  if (!response.ok) throw new Error(String(response.status));
  return (await response.json()) as T;
}

/** Loads one thing from the API, with a way to try again. */
export function useApi<T>(path: string): Loaded<T> {
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<{ data?: T; failed?: boolean }>({});
  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  useEffect(() => {
    let current = true;
    setLoaded({});
    get<T>(path).then(
      (data) => current && setLoaded({ data }),
      () => current && setLoaded({ failed: true }),
    );
    return () => {
      current = false;
    };
  }, [path, attempt]);
  if (loaded.failed) return { state: "error", retry };
  return loaded.data === undefined ? { state: "loading" } : { state: "ready", data: loaded.data };
}

export const askQuestion = (question: string): Promise<Answer> =>
  get<Answer>("/api/ask", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ question }),
  });
