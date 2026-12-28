import home from "../../content/home.json";
import { useApi } from "../api";
import { LoadError, PageTitle } from "../components/Layout";
import { SquareKey, Squares } from "../components/Squares";
import type { Results as Data } from "../types";

const { original, v11, real, live, site } = home;
const pct = (n: number) => `${(n * 100).toFixed(1)}%`;

function Set({ id, name, about, children }: { id: string; name: string; about: string; children: React.ReactNode }) {
  return (
    <section id={id} aria-labelledby={`${id}-name`} className="grid scroll-mt-4 gap-x-12 gap-y-5 border-t-2 border-strong pt-5 pb-12 md:grid-cols-[4fr_8fr]">
      <div>
        <h2 id={`${id}-name`} className="text-[1.6rem] leading-tight">{name}</h2>
        <p className="mt-1.5 max-w-[34ch] text-soft">{about}</p>
      </div>
      <div className="grid gap-9">{children}</div>
    </section>
  );
}

function Count({ n, of, squares, children }: { n: number; of: number; squares: [number, number, number?]; children: React.ReactNode }) {
  return (
    <div className="grid gap-x-8 gap-y-2 md:grid-cols-[8.4rem_1fr]">
      <p className="figure text-[2rem] md:text-[2.5rem]">{n}<span className="text-[1.15rem]"> of {of}</span></p>
      <div>
        <Squares right={squares[0]} wrong={squares[1]} refused={squares[2]} what="in this test" />
        <p className="mt-2 max-w-[56ch]">{children}</p>
      </div>
    </div>
  );
}

function Facts({ rows, head }: { rows: [React.ReactNode, ...string[]][]; head?: string[] }) {
  return (
    <table className="w-full max-w-[44rem] border-collapse">
      {head && <thead><tr>{head.map((h, i) => <th key={h} scope="col" className={`border-b border-strong pb-2 font-semibold ${i ? "pl-4 text-right" : "text-left"}`}>{h}</th>)}</tr></thead>}
      <tbody>
        {rows.map(([name, ...values], row) => (
          <tr key={row} className="border-b border-rule">
            <th scope="row" className="py-2 text-left font-normal">{name}</th>
            {values.map((v, i) => <td key={i} className="py-2 pl-4 text-right align-top font-semibold whitespace-nowrap">{v}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const OUTCOME_WORDS: Record<string, string> = {
  "wrong answer": "Wrong answer", "refused, but the answer is there": "Refused, though the answer is there",
  "answered, but there is no answer": "Answered, though there is no answer",
};

function Marks({ marks }: { marks: Data["real"]["marks"] }) {
  const missed = marks.filter((m) => m.outcome in OUTCOME_WORDS);
  return (
    <details className="border-y border-rule">
      <summary className="flex min-h-11 cursor-pointer items-center gap-4 py-3 font-semibold text-accent">All {missed.length} answers that were not right, and why</summary>
      <ul className="pb-3">
        {missed.map((m) => (
          <li key={m.id} className="grid gap-x-5 border-t border-rule py-2.5 md:grid-cols-[3.2rem_13rem_1fr]">
            <span className="font-semibold tabular-nums">Q{m.id}</span>
            <span className="text-soft">{OUTCOME_WORDS[m.outcome]}{m.language === "English" ? "" : `, in ${m.language}`}</span>
            <span>{m.reason}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}

export function Results() {
  const loaded = useApi<Data>("/api/metrics");
  const more = loaded.state === "ready" ? loaded.data : null;
  return (
    <>
      <PageTitle title="The results, good and bad">
        <p>
          Every figure comes from a recorded test. All but the last set are of the system on my Mac. The last is of the live models on this
          site, which are a different system. The tests used different material, so do not compare one with another.
        </p>
      </PageTitle>
      <div className="pb-7">
        <p className="mb-2">Each square is one document, one planted error or one question.</p>
        <SquareKey />
      </div>

      <Set id="original" name="Original test" about={`${original.documents} made-up loan, claim and identity documents.`}>
        <Count n={original.caught} of={original.planted} squares={[original.caught, original.planted - original.caught]}>
          planted errors were caught. Each one was an error that a rule had been written to catch, so this tests the rules, not the
          system’s judgement.
        </Count>
        <Count n={original.approved - original.wrong} of={original.approved} squares={[original.approved - original.wrong, original.wrong]}>
          documents approved without a person were fully right. The other {original.wrong} had a wrong field.{" "}
          {original.empty_box_as_name} read an empty box as a name, and {original.name_reversed} stored a name in the wrong order.
        </Count>
        <Facts rows={[
          ["Field score (F1), all documents", pct(original.f1)],
          ["Field score (F1), documents with their own text", pct(original.f1_text)],
          ["Field score (F1), scans", pct(original.f1_scans)],
          [`Of ${original.unplanted} documents with no planted error, those that had a mistake anyway`, String(original.unplanted_errors)],
          ["Of those, sent to a person", String(original.unplanted_caught)],
        ]} />
        <p className="max-w-[62ch] text-soft">F1 is one score for two things: how many of the fields were found, and how many of the values found were right.</p>
      </Set>

      <Set id="v11" name="Version 1.1" about={`Two rules were added, then tested on ${v11.documents} new made-up documents. Both versions used the same model answers.`}>
        <Count n={v11.old.approved - v11.old.wrong} of={v11.old.approved} squares={[v11.old.approved - v11.old.wrong, v11.old.wrong]}>
          approved documents were fully right with the old version. {v11.old.wrong} had a wrong field.
        </Count>
        <Count n={v11.new.approved - v11.new.wrong} of={v11.new.approved} squares={[v11.new.approved - v11.new.wrong, v11.new.wrong]}>
          approved documents were fully right with version 1.1. {v11.new.wrong} still had a wrong field, and one of those was caused by
          the fix.
        </Count>
        <Facts head={["", "Old", "Version 1.1"]} rows={[
          ["Field score (F1)", pct(v11.old.f1), pct(v11.new.f1)],
          ["Values stored for an empty box", String(v11.old.invented), String(v11.new.invented)],
        ]} />
        <p className="max-w-[62ch] text-soft">The new documents were made up by the same author, so this shows that the rules work, not that they cover everything.</p>
      </Set>

      <Set id="real" name="Real public documents" about={`${real.questions} new questions on ${real.documents} real documents from insurers, lenders and regulators. Asked once each.`}>
        <Count n={real.correct} of={real.answerable} squares={[real.correct, real.wrong, real.wrongly_refused]}>
          questions were answered correctly. {real.wrong} answers were wrong, and {real.wrongly_refused} were refused although the answer
          was there.
        </Count>
        <Count n={real.refused} of={real.no_answer} squares={[real.refused, real.answered_anyway]}>
          questions with no answer were refused, as they should be. The other {real.answered_anyway} got an answer anyway. One invented a
          deadline for a regulator’s decision.
        </Count>
        <div className="border-l-[3px] border-strong pl-4">
          <p className="font-semibold">Who marked this</p>
          <p className="mt-1 max-w-[62ch]">From the project owner: “{real.marked_by}”</p>
          <p className="mt-2 max-w-[62ch]">{real.questions_checked}</p>
          <p className="mt-2 max-w-[62ch]">Three marks were close calls. Depending on how they go, the number correct is {real.lowest} to {real.highest} of {real.answerable}.</p>
        </div>
        <Facts rows={[
          ["The search found the right page", `${real.right_page} of ${real.answerable}`],
          ["Answers that cite a right page", `${real.citation_correct} of ${real.answered}`],
          ["Answers citing text the model was never shown", `${real.cited_unseen} of ${real.questions}`],
          ["Questions stopped by the evidence threshold", `${real.refused_by_threshold} of ${real.questions}`],
          ["Failures where the search missed the fact", `${real.search_missed} of ${real.search_missed + real.model_misread}`],
          ["Failures where the model had the fact and got it wrong", `${real.model_misread} of ${real.search_missed + real.model_misread}`],
        ]} />
        <Facts head={["Language", "Correct", "Rightly refused"]} rows={real.languages.map((l) =>
          [l.name, `${l.correct} of ${l.answerable}`, `${l.refused} of ${l.no_answer}`] as [string, ...string[]])} />
        <p className="max-w-[62ch] text-soft">Three questions each in Hindi and Telugu are too few to say anything general about either language.</p>
        <div className="min-h-14">
          {loaded.state === "loading" && <p className="skeleton h-12" role="status"><span className="sr-only">Loading the list of wrong answers</span></p>}
          {loaded.state === "error" && <LoadError what="The list of wrong answers" retry={loaded.retry} />}
          {more && <Marks marks={more.real.marks} />}
        </div>
      </Set>

      <Set id="summaries" name="Questions on short summaries" about="An easier, earlier test, on 15 summaries written for this project.">
        <div className="min-h-32">
          {more && (
            <Facts rows={[
              ["Questions with no answer that were refused", `${more.summaries.refused} of ${more.summaries.no_answer}`],
              ["Cited documents that were right", pct(more.summaries.citation_precision)],
              [`Answers that were correct, of ${more.summaries.answerable}`, "Not measured"],
            ]} />
          )}
          {loaded.state === "loading" && <p className="skeleton h-28" role="status"><span className="sr-only">Loading</span></p>}
          {loaded.state === "error" && <LoadError what="This table" retry={loaded.retry} />}
        </div>
      </Set>

      <Set id="live" name="The live models on this site" about="A different system from everything above. Cloudflare runs these models, not my Mac.">
        <div className="grid gap-x-8 gap-y-1.5 md:grid-cols-[8.4rem_1fr]">
          <p className="figure text-[1.6rem]">{live.correct}<span className="text-[1.05rem]"> of {live.answerable}</span></p>
          <div className="grid max-w-[62ch] gap-2">
            <p>
              questions were answered correctly. This was an easy test: <strong>the questions were written from the same {site.summaries} short
              summaries that hold the answers. The live models have never been tried on real documents.</strong>
            </p>
            <p>
              {live.wrong} answers were wrong, and {live.wrongly_refused} question was refused although the answer was there. On real documents,
              the system on my Mac got <a className="link" href="#real">{real.correct} of {real.answerable}</a>.
            </p>
          </div>
        </div>
        <Facts rows={[
          ["Questions with no answer that were refused", `${live.refused} of ${live.no_answer}`],
          [<>Readable fields read correctly, on {live.pages} sample pages<strong className="mt-1 block max-w-[56ch]">{live.later}</strong></>, `${live.right} of ${live.readable}`],
          ["Covered fields given a made-up value", `${live.made_up} of ${live.covered}`],
        ]} />
        <p className="max-w-[62ch] text-soft">It was one run. The sample pages are clean and computer-made, and a hosted model can change without notice.</p>
        <p className="max-w-[62ch]">From the project owner: “{live.marked_by}”</p>
      </Set>
    </>
  );
}
