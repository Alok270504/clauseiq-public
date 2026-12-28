import { useState } from "react";
import home from "../../content/home.json";
import { useApi } from "../api";
import { OUTCOMES } from "../components/Entries";
import { LoadError, PageTitle } from "../components/Layout";
import type { DocSummary } from "../types";

const { original, site } = home;
const grid = "grid grid-cols-[64px_1fr] gap-x-4 gap-y-1 md:grid-cols-[72px_minmax(0,1fr)_6.5rem_13rem] md:gap-x-7";

function Choice({ name, options, value, set }: { name: string; options: [string, string][]; value: string; set: (v: string) => void }) {
  return (
    <div role="group" aria-label={name} className="flex flex-wrap gap-2">
      {options.map(([key, label]) => (
        <button key={key} type="button" className="btn" aria-pressed={value === key} onClick={() => set(key)}>{label}</button>
      ))}
    </div>
  );
}

function List({ docs, clear }: { docs: DocSummary[]; clear: () => void }) {
  if (!docs.length) {
    return (
      <div className="border-b border-rule py-10">
        <p className="font-display text-[1.35rem] font-medium">None of the 12 match both choices.</p>
        <button type="button" className="btn mt-3" onClick={clear}>Show all of them</button>
      </div>
    );
  }
  return (
    <ul>
      {docs.map((d) => {
        const o = OUTCOMES[d.outcome]!;
        return (
          <li key={d.slug} className={`${grid} relative items-start border-b border-rule py-4 hover:bg-wash`}>
            <img src={`/pages/${d.slug}-1-small.webp`} width={240} height={Math.round(240 * d.ratio)} alt="" loading="lazy" className="row-span-3 border border-rule md:row-span-1" />
            <div>
              <h2 className="text-[1.2rem] leading-snug">
                <a href={`/documents/${d.slug}`} className="text-accent decoration-1 underline-offset-4 after:absolute after:inset-0 hover:underline">{d.title}</a>
              </h2>
              <p className="mt-0.5 max-w-[60ch] text-[0.98rem]">{d.why}</p>
            </div>
            <p className="tabular-nums md:text-right"><span className="text-soft md:hidden">Confidence </span>{d.confidence.toFixed(2)}</p>
            <p className={`font-semibold ${o.text}`}>{o.name}</p>
          </li>
        );
      })}
    </ul>
  );
}

export function Documents() {
  const loaded = useApi<DocSummary[]>("/api/documents");
  const [outcome, setOutcome] = useState("all");
  const [kind, setKind] = useState("all");
  const review = original.documents - original.approved;
  return (
    <>
      <PageTitle title="Twelve documents, and what happened to them">
        <p>
          These {site.documents} were hand-picked to show different outcomes. They are not typical. Of all {original.documents} documents
          in the test, {original.approved} were approved, {original.wrong} of those with a wrong field, and {review} went to a person.
        </p>
      </PageTitle>
      <p className="mb-6 max-w-[80ch] border-l-[3px] border-rule pl-4">
        These results come from the original version, commit {original.commit}, before the two rules added in version 1.1. Those rules
        correct all three wrong approvals shown here. That proves little, because the rules were designed on these same documents.{" "}
        <a className="link" href="/results">See how version 1.1 did on new ones</a>
      </p>
      <div className="flex flex-wrap gap-x-8 gap-y-3 pb-5">
        <Choice name="Outcome" value={outcome} set={setOutcome}
          options={[["all", "All outcomes"], ["approved", "Approved"], ["approved_wrong", "Approved, but wrong"], ["review", "Sent to review"]]} />
        <Choice name="Kind of document" value={kind} set={setKind}
          options={[["all", "All kinds"], ["Loan", "Loans"], ["Claim", "Claims"], ["Identity", "Identity"], ["Address proof", "Address proof"]]} />
      </div>
      <div className={`${grid} hidden border-b border-strong pb-2 text-[0.92rem] font-semibold text-soft md:grid`} aria-hidden="true">
        <span /><span>Document</span><span className="text-right">Confidence</span><span>Outcome</span>
      </div>
      <div aria-live="polite" aria-busy={loaded.state === "loading"}>
        {loaded.state === "loading" && (
          <div>
            <p className="sr-only">Loading the documents</p>
            {Array.from({ length: site.documents }, (_, i) => (
              <div key={i} className={`${grid} border-b border-rule py-4`} aria-hidden="true">
                <span className="skeleton block aspect-[1/1.414]" />
                <span className="grid content-start gap-2 pt-1"><span className="skeleton h-5 w-3/5" /><span className="skeleton h-4 w-11/12" /></span>
              </div>
            ))}
          </div>
        )}
        {loaded.state === "error" && <LoadError what="The list of documents" retry={loaded.retry} />}
        {loaded.state === "ready" && (
          <List docs={loaded.data.filter((d) => (outcome === "all" || d.outcome === outcome) && (kind === "all" || d.kind === kind))}
            clear={() => { setOutcome("all"); setKind("all"); }} />
        )}
      </div>
    </>
  );
}
