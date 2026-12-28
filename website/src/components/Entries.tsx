import type { ReactNode } from "react";
import type { Doc, Field } from "../types";

export const OUTCOMES: Record<string, { name: string; tone: string; text: string }> = {
  approved: { name: "Approved", tone: "ok", text: "text-ok" },
  approved_wrong: { name: "Approved, but wrong", tone: "wrong", text: "text-bad" },
  review: { name: "Sent to review", tone: "review", text: "text-warn" },
};

const checkColour = (f: Field) =>
  f.status === "fail" ? "font-semibold text-warn" : f.status === "pass" ? "text-ok" : "text-soft";

type Props = { fields: Field[]; now: number | null; pick: (index: number) => void; shown?: number };

/** The extracted fields, as entries in a statement. `shown` hides the ones still to come. */
export function Entries({ fields, now, pick, shown = fields.length }: Props) {
  return (
    <table className="entries">
      <caption className="sr-only">Extracted fields. Choose one to find it on the page.</caption>
      <thead>
        <tr><th scope="col">Field</th><th scope="col">Read as</th><th scope="col" className="conf">Confidence</th><th scope="col">Check</th></tr>
      </thead>
      <tbody>
        {fields.map((f, i) => {
          const later = { className: "later block", "data-shown": i < shown };
          return (
            <tr key={f.name} data-now={i === now} onClick={() => pick(i)}>
              <td>
                <button type="button" className="text-left" aria-pressed={i === now}>{f.label}</button>
              </td>
              <td className="val font-semibold">
                <span {...later}>{f.value || <span className="font-normal text-soft">Nothing there</span>}</span>
              </td>
              <td className="conf"><span {...later}><span className="text-soft md:hidden">Confidence </span>{f.confidence.toFixed(2)}</span></td>
              <td className="chk">
                <span {...later}>
                  <span className={checkColour(f)}>{f.check}</span>
                  {!f.correct && (
                    <span className="block font-semibold text-bad">
                      Wrong{f.should_be ? `: should be ${f.should_be}` : ""}
                    </span>
                  )}
                </span>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** The last line of the statement, with a double rule under it. */
export function Decision({ doc, shown = true, children }: { doc: Pick<Doc, "outcome" | "why">; shown?: boolean; children?: ReactNode }) {
  const o = OUTCOMES[doc.outcome]!;
  return (
    <div className="decision" data-tone={shown ? o.tone : undefined}>
      <div className="later grid gap-x-6 gap-y-1 md:grid-cols-[auto_1fr] md:items-baseline" data-shown={shown}>
        <p className={`figure text-[1.65rem] ${o.text}`}>{o.name}</p>
        <div><p>{doc.why}</p>{children}</div>
      </div>
    </div>
  );
}
