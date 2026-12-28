/**
 * Counts live requests, so that one visitor cannot use up the day and the day cannot pass the cap.
 * It holds three things: the date, the units used, and a count for each scrambled visitor address.
 * No question, answer or address is ever sent to it. Everything is deleted when the day ends.
 */
import settings from "../live/settings.json";

const { limits } = settings;
export type Kind = "question" | "page";
export type Refusal = "daily_cap" | "visitor_minute" | "visitor_day";
export type Reserved = { ok: true; day: string } | { ok: false; reason: Refusal };
type Visitor = { question: number; page: number; recent: number[] };
export type Storage = {
  get<T>(key: string): Promise<T | undefined>;
  put(entries: Record<string, unknown>): Promise<void>;
  deleteAll(): Promise<void>;
  setAlarm(at: number): Promise<void>;
};

const dayOf = (now: number): string => new Date(now).toISOString().slice(0, 10);
const nextDay = (now: number): number => Date.parse(`${dayOf(now)}T00:00:00Z`) + 86_400_000;
const PER_DAY: Record<Kind, number> = { question: limits.questions_per_day, page: limits.pages_per_day };

export class Ledger {
  private readonly storage: Storage;

  constructor(ctx: { storage: Storage }) {
    this.storage = ctx.storage;
  }

  /** Sets units aside before a model is called, or says why not. */
  async reserve(kind: Kind, visitor: string, units: number, now = Date.now()): Promise<Reserved> {
    const day = dayOf(now);
    if ((await this.storage.get<string>("day")) !== day) {
      await this.storage.deleteAll();
      await this.storage.put({ day, used: 0 });
      await this.storage.setAlarm(nextDay(now));
    }
    const used = (await this.storage.get<number>("used")) ?? 0;
    if (used + units > limits.daily_units) return { ok: false, reason: "daily_cap" };
    const key = `visitor:${visitor}`;
    const seen = (await this.storage.get<Visitor>(key)) ?? { question: 0, page: 0, recent: [] };
    if (seen[kind] >= PER_DAY[kind]) return { ok: false, reason: "visitor_day" };
    const recent = seen.recent.filter((at) => now - at < 60_000);
    if (recent.length >= limits.per_minute) return { ok: false, reason: "visitor_minute" };
    await this.storage.put({ used: used + units, [key]: { ...seen, [kind]: seen[kind] + 1, recent: [...recent, now] } });
    return { ok: true, day };
  }

  /** Replaces the units set aside with the units really used. */
  async settle(day: string, difference: number): Promise<void> {
    if ((await this.storage.get<string>("day")) !== day) return;
    const used = (await this.storage.get<number>("used")) ?? 0;
    await this.storage.put({ used: Math.max(0, used + difference) });
  }

  /** Runs at midnight UTC, whether or not anybody visits. */
  async alarm(): Promise<void> {
    await this.storage.deleteAll();
  }

  async fetch(request: Request): Promise<Response> {
    const m = (await request.json()) as { kind: Kind; visitor: string; units: number } | { day: string; difference: number };
    if ("difference" in m) {
      await this.settle(m.day, m.difference);
      return Response.json({ ok: true });
    }
    return Response.json(await this.reserve(m.kind, m.visitor, m.units));
  }
}
