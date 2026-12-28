import { useState } from "react";
import { compare } from "../../worker/compare";
import { useApi } from "../api";
import { Decision, Entries } from "../components/Entries";
import { LoadError } from "../components/Layout";
import { AboutTheModel, HowVisitsAreCounted, PER_DAY, Tag } from "../components/Live";
import { PageView } from "../components/PageView";
import { useReading } from "../live";
import type { Doc, Field } from "../types";

export type Listed = { slug: string; title: string };

function whyNoMark(doc: Doc, index: number | null): string | null {
  const field = index === null ? null : doc.fields[index];
  if (!field || field.box) return null;
  return doc.scanned
    ? "This page is a scan. The run did not record where each field is, so nothing is marked."
    : "The line the model quoted is not printed word for word, so its place is not marked.";
}

/** What the live reading of one field came to, judged against what is printed on the page. */
function verdict(field: Field, live: string): { text: string; tone: string } {
  const printed = field.correct ? field.value : field.should_be === "left blank" ? "" : (field.should_be ?? field.value);
  const state = compare(printed, live || null);
  if (state === "covered") return { text: "Covered on the page", tone: "text-soft" };
  if (state === "invented") return { text: "Made up: it is covered", tone: "font-semibold text-bad" };
  if (state === "same") return field.correct ? { text: "Same", tone: "text-soft" } : { text: "Right, where the recorded run was wrong", tone: "text-ok" };
  return { text: `Wrong: the page says ${printed || "nothing"}`, tone: "font-semibold text-bad" };
}

function ReadLive({ doc }: { doc: Doc }) {
  const [reading, read] = useReading(doc.slug);
  const waiting = reading.state === "loading";
  return (
    <section className="mt-14 border-t-2 border-strong pt-5" aria-labelledby="live">
      <div className="grid gap-x-10 gap-y-4 md:grid-cols-[10fr_12fr]">
        <div>
          <h2 id="live" className="flex flex-wrap items-center gap-3 text-[1.6rem]">Read this page live <Tag kind="live" /></h2>
          <p className="mt-2 mb-4 max-w-[52ch]">
            Send this sample picture{doc.pages > 1 ? " (page 1, where the fields are)" : ""} to a model now, and see its fields beside the recorded ones.
          </p>
          <button type="button" className="btn border-ink bg-ink text-paper disabled:opacity-50" onClick={read} disabled={waiting}>
            {waiting ? "Reading" : reading.state === "ready" ? "Read it again" : "Read this page live"}
          </button>
        </div>
        <div className="grid content-start gap-2">
          <AboutTheModel>It sees the picture with names and numbers already covered, as you do.</AboutTheModel>
          <HowVisitsAreCounted>You can have {PER_DAY.pages} pages read a day.</HowVisitsAreCounted>
        </div>
      </div>
      <div className="mt-6" aria-live="polite">
        {waiting && (
          <div className="grid gap-4" role="status"><p>The model is reading the page. This takes a few seconds.</p>
            {doc.fields.map((f) => <span key={f.name} className="skeleton h-5" aria-hidden="true" />)}
          </div>
        )}
        {reading.state === "none" && (
          <div role="alert" className="border-y border-strong py-5">
            <p className="font-display text-[1.35rem] font-medium">No live reading</p>
            <p className="mt-1">{reading.message} The recorded fields above are not affected.</p>
          </div>
        )}
        {reading.state === "ready" && (
          <table className="entries live-entries">
            <caption className="sr-only">Each field as it was recorded, and as the live model has just read it.</caption>
            <thead><tr><th scope="col">Field</th><th scope="col">Recorded</th><th scope="col">Live</th><th scope="col">Compared with the page</th></tr></thead>
            <tbody>
              {doc.fields.map((f) => {
                const live = reading.data.fields.find((x) => x.name === f.name)?.live ?? "";
                const { text, tone } = verdict(f, live);
                return (
                  <tr key={f.name}>
                    <th scope="row">{f.label}</th>
                    <td><span className="phone-label">Recorded</span>{f.value || <span className="text-soft">Nothing there</span>}</td>
                    <td className="font-semibold"><span className="phone-label">Live</span><span className="min-w-0 break-words">{live || <span className="font-normal text-soft">Nothing there</span>}</span></td>
                    <td className={tone}>{text}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}

function Body({ doc }: { doc: Doc }) {
  const telling = doc.fields.findIndex((f) => !f.correct || f.status === "fail");
  const [now, setNow] = useState<number | null>(telling < 0 ? null : telling);
  const [page, setPage] = useState(1);
  const field = now === null ? null : (doc.fields[now] ?? null);
  const note = whyNoMark(doc, now);
  return (
    <>
    <h2 className="mb-3 flex items-center gap-3 text-[1.45rem]">What ClauseIQ read <Tag kind="recorded" /></h2>
    <div className="grid items-start gap-x-10 border-t-2 border-strong pt-5 md:grid-cols-[10fr_12fr]">
      <div className="z-10 bg-paper max-md:sticky max-md:top-0 max-md:-mx-[18px] max-md:px-[18px] max-md:pt-2 max-md:pb-2 md:sticky md:top-4">
        <PageView doc={doc} page={page} field={field} eager />
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          {doc.pages > 1 && Array.from({ length: doc.pages }, (_, i) => (
            <button key={i} type="button" className="btn" aria-pressed={page === i + 1} onClick={() => setPage(i + 1)}>Page {i + 1}</button>
          ))}
          <p className="text-[0.95rem] text-soft" aria-live="polite">{note ?? "Choose a field to mark it. Tap the page to enlarge it."}</p>
        </div>
      </div>
      <div className="mt-4 md:mt-0">
        <Entries fields={doc.fields} now={now} pick={(i) => { setNow(i); setPage(doc.fields[i]?.page ?? 1); }} />
        <Decision doc={doc}>
          {doc.planted && <p className="mt-1 text-[0.97rem]">This fault was planted to test the rule.</p>}
        </Decision>
        <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-5 text-[0.97rem]">
          <dt className="text-soft">Document confidence</dt><dd className="tabular-nums">{doc.confidence.toFixed(2)}</dd>
          <dt className="text-soft">Read from</dt><dd>{doc.scanned ? "A scan, using OCR" : "The PDF’s own text"}</dd>
          <dt className="text-soft">Version</dt><dd>Original, before version 1.1</dd>
        </dl>
        <p className="mt-4 max-w-[62ch] text-[0.97rem] text-soft">
          Company names and official headings are covered or replaced. Identity numbers are shortened in the picture and in the
          fields, so you may see fewer characters than the model did.
        </p>
      </div>
    </div>
    <ReadLive doc={doc} />
    </>
  );
}

export function Document({ slug, title, all }: Listed & { all: Listed[] }) {
  const loaded = useApi<Doc>(`/api/documents/${slug}`);
  const at = all.findIndex((d) => d.slug === slug);
  const before = all[at - 1];
  const after = all[at + 1];
  return (
    <>
      <div className="pt-7 pb-6">
        <a className="link inline-flex min-h-11 items-center" href="/documents">All 12 documents</a>
        <h1 className="mt-1 text-[clamp(1.9rem,3.6vw,2.8rem)] leading-[1.08]">{title}</h1>
      </div>
      <div className="min-h-[70vh]" aria-busy={loaded.state === "loading"}>
        {loaded.state === "loading" && (
          <div className="grid gap-x-10 gap-y-4 border-t-2 border-strong pt-5 md:grid-cols-[10fr_12fr]">
            <p className="sr-only" role="status">Loading the document</p>
            <span className="skeleton block aspect-[1/0.62] md:aspect-[1/1.414]" aria-hidden="true" />
            <span className="grid content-start gap-5" aria-hidden="true">
              {Array.from({ length: 10 }, (_, i) => <span key={i} className="skeleton h-5" />)}
            </span>
          </div>
        )}
        {loaded.state === "error" && <LoadError what="This document" retry={loaded.retry} />}
        {loaded.state === "ready" && <Body doc={loaded.data} />}
      </div>
      <nav aria-label="Other documents" className="mt-14 flex flex-wrap justify-between gap-x-8 border-t border-rule pt-2">
        {before ? <a className="link flex min-h-11 items-center" href={`/documents/${before.slug}`}>Previous: {before.title}</a> : <span />}
        {after && <a className="link flex min-h-11 items-center" href={`/documents/${after.slug}`}>Next: {after.title}</a>}
      </nav>
    </>
  );
}
