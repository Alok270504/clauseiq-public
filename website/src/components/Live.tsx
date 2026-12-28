import type { ReactNode } from "react";
import local from "../../content/settings.json";
import { limits, model } from "../live";

/** Says whether something was made just now or recorded earlier. */
export function Tag({ kind }: { kind: "live" | "recorded" }) {
  return <span className="tag" data-kind={kind}>{kind === "live" ? "Live" : "Recorded"}</span>;
}

/** What a visitor should know before anything of theirs, or on their behalf, is sent. */
export function AboutTheModel({ children }: { children?: ReactNode }) {
  return (
    <p className="text-[0.95rem] text-soft">
      Live results come from {model.name}, a pretrained {model.maker} model that Cloudflare runs. It is not the model I tested on my Mac, which
      is a smaller, older one ({local.model}), and the published scores do not apply to it. It had{" "}
      <a className="link" href="/results#live">one easy test of its own</a>. {children}
    </p>
  );
}

export function HowVisitsAreCounted({ children }: { children: ReactNode }) {
  return (
    <p className="text-[0.95rem] text-soft">
      {children} To count this, the site keeps a scrambled form of your network address, made with a secret key, and deletes it every day.
      Everybody together shares a daily limit too.
    </p>
  );
}

export const PER_DAY = { questions: limits.questions_per_day, pages: limits.pages_per_day };
export const NOT_ADVICE = "Based on short summaries written for this project. They may be incomplete or out of date. Not legal advice.";
