import { type FormEvent, useEffect, useRef, useState } from "react";
import home from "../../content/home.json";
import type { LiveAnswer } from "../../worker/live";
import { askQuestion, useApi } from "../api";
import { LoadError, PageTitle } from "../components/Layout";
import { AboutTheModel, HowVisitsAreCounted, NOT_ADVICE, PER_DAY, Tag } from "../components/Live";
import { askLive, limits } from "../live";
import type { Answer, QuestionSummary } from "../types";

const { real, site } = home;
const CITATION = /\[([\w-]+), page \d+, chunk (\d+)\]/g;

type Shown =
  | { state: "idle" }
  | { state: "loading"; question: string; live: boolean }
  | { state: "error"; question: string }
  | { state: "ready"; question: string; answer: Answer }
  | { state: "live"; question: string; answer: LiveAnswer }
  /** The live model gave nothing. `answer` is the recorded one, when that question was recorded. */
  | { state: "not-live"; question: string; message: string; answer: Answer | null };

/** Replaces each long citation in the recorded text with the number of the excerpt it names. */
function AnswerText({ answer }: { answer: Extract<Answer, { found: true }> }) {
  const parts: React.ReactNode[] = [];
  let from = 0;
  for (const m of answer.answer.matchAll(CITATION)) {
    const at = answer.excerpts.findIndex((e) => e.id === `${m[1]}#${m[2]}`);
    parts.push(answer.answer.slice(from, m.index).trimEnd());
    parts.push(
      <a key={m.index} href={`#excerpt-${at + 1}`} className="link ml-0.5 whitespace-nowrap" aria-label={`Excerpt ${at + 1}`}>[{at + 1}]</a>,
    );
    from = m.index + m[0].length;
  }
  parts.push(answer.answer.slice(from));
  return <p className="max-w-[64ch] text-[1.12rem]">{parts}</p>;
}

const WHY_NONE = {
  search: "Nothing in the summaries was close enough, so the model was not asked.",
  model: "The model was given the closest summaries, and said that they do not hold the answer.",
  check: "The model’s reply did not say which text it used, so it is not shown.",
};

function Excerpt({ e, number, open }: { e: LiveAnswer["excerpts"][number]; number: number; open: boolean }) {
  return (
    <li className="border-b border-rule">
      <details open={open} className="px-2 py-1">
        <summary className="flex min-h-11 cursor-pointer flex-wrap items-center gap-x-3 py-1.5">
          <span className="font-semibold">[{number}] {e.title}</span>
          <span className="text-[0.95rem] text-soft">{e.topic} summary{e.cited ? ", used in the answer" : ""}</span>
        </summary>
        <div className="pb-3">{e.text.map((t, k) => <p key={k} className="mt-1 max-w-[72ch] text-[0.98rem]">{t}</p>)}</div>
      </details>
    </li>
  );
}

function LiveResult({ question, answer }: { question: string; answer: LiveAnswer }) {
  const sources = answer.excerpts.map((e, i) => ({ e, number: i + 1 })).filter((s) => s.e.cited);
  return (
    <article>
      <p className="mb-2"><Tag kind="live" /></p>
      <h2 className="text-[clamp(1.4rem,2.6vw,1.9rem)] leading-tight break-words">{question}</h2>
      <div className="mt-4 border-l-[3px] border-accent pl-4">
        {answer.found ? (
          <>
            <p className="max-w-[64ch] text-[1.12rem]">{answer.answer}</p>
            <p className="mt-2 text-soft">
              {sources.length > 1 ? "Sources: " : "Source: "}
              {sources.map((s, i) => <span key={s.number}>{i > 0 && "; "}[{s.number}] {s.e.title}</span>)}
            </p>
          </>
        ) : (
          <>
            <p className="font-semibold">Refused: no answer in the summaries</p>
            <p className="mt-1 max-w-[60ch]">{WHY_NONE[answer.refused_by ?? "model"]}</p>
          </>
        )}
        <p className="mt-3 max-w-[64ch] text-[0.97rem] text-soft">{NOT_ADVICE}</p>
      </div>
      <h3 className="mt-9 border-b border-strong pb-2 text-[1.2rem]">{answer.refused_by === "search" ? "The closest text the search found" : "The text the model was given"}</h3>
      <ol>{answer.excerpts.map((e, i) => <Excerpt key={e.id} e={e} number={i + 1} open={e.cited} />)}</ol>
    </article>
  );
}

function Result({ shown, retry }: { shown: Exclude<Shown, { state: "idle" }>; retry: () => void }) {
  if (shown.state === "error") return <LoadError what="The answer" retry={retry} />;
  if (shown.state === "loading") {
    return (
      <div className="grid gap-3" role="status">
        {shown.live
          ? <p className="mb-1 flex flex-wrap items-center gap-2.5"><Tag kind="live" />Searching the summaries and asking the model. This takes a few seconds.</p>
          : <span className="sr-only">Loading the answer</span>}
        <span className="skeleton h-7 w-4/5" /><span className="skeleton h-5" /><span className="skeleton h-5 w-11/12" /><span className="skeleton h-5 w-2/3" />
      </div>
    );
  }
  if (shown.state === "live") return <LiveResult question={shown.question} answer={shown.answer} />;
  if (shown.state === "not-live") {
    const recorded = shown.answer?.found ? shown.answer : null;
    return (
      <>
        <div role="alert" className="mb-8 border-y border-strong py-5">
          <h2 className="text-[1.6rem]">No live answer</h2>
          <p className="mt-2 max-w-[56ch]">{shown.message}</p>
          <p className="mt-1 max-w-[56ch]">
            {recorded ? "That question was recorded earlier, so here is the recorded answer." : `The ${site.recorded_questions} recorded questions still work. Pick one from the list.`}
          </p>
        </div>
        {recorded && <Recorded answer={recorded} />}
      </>
    );
  }
  if (!shown.answer.found) return <LoadError what="That recorded answer" retry={retry} />;
  return <Recorded answer={shown.answer} />;
}

function Recorded({ answer }: { answer: Extract<Answer, { found: true }> }) {
  return (
    <article>
      <p className="mb-2"><Tag kind="recorded" /></p>
      <h2 className="text-[clamp(1.4rem,2.6vw,1.9rem)] leading-tight">{answer.question}</h2>
      <div className="mt-4">
        {answer.refused ? (
          <div className="border-l-[3px] border-strong pl-4">
            <p className="font-semibold">Refused: not enough evidence</p>
            <p className="mt-1 max-w-[60ch]">{answer.answer}</p>
            <p className="mt-2 max-w-[60ch] text-soft">
              {answer.refused_by === "threshold"
                ? "Nothing in the summaries was close enough, so the model was never asked."
                : "The search found related text, so the model was asked. It said the answer was not there."}{" "}
              The summaries do not cover this question, so refusing was right.
            </p>
          </div>
        ) : <AnswerText answer={answer} />}
      </div>
      <h3 className="mt-9 border-b border-strong pb-2 text-[1.2rem]">
        {answer.refused ? "The closest text the search found" : "The text the model was given"}
      </h3>
      <ol>
        {answer.excerpts.map((e, i) => (
          <li key={e.id} id={`excerpt-${i + 1}`} className="scroll-mt-4 border-b border-rule px-2 py-4 target:bg-wash">
            <p className="flex flex-wrap items-baseline gap-x-3">
              <span className="font-semibold">[{i + 1}] {e.title}</span>
              <span className="text-[0.95rem] text-soft">{e.topic} summary, similarity {e.similarity.toFixed(2)}{e.cited ? ", cited" : ""}</span>
            </p>
            {e.text.map((t, k) => <p key={k} className="mt-2 max-w-[72ch] text-[0.98rem]">{t}</p>)}
          </li>
        ))}
      </ol>
    </article>
  );
}

export function Ask() {
  const list = useApi<QuestionSummary[]>("/api/questions");
  const [text, setText] = useState("");
  const [shown, setShown] = useState<Shown>({ state: "idle" });
  const result = useRef<HTMLDivElement>(null);
  const latest = useRef(0);

  const ask = async (question: string, move = true) => {
    const turn = ++latest.current;
    setShown({ state: "loading", question, live: false });
    if (move) result.current?.scrollIntoView({ block: "start" });
    try {
      const answer = await askQuestion(question);
      if (turn === latest.current) setShown({ state: "ready", question, answer });
    } catch {
      if (turn === latest.current) setShown({ state: "error", question });
    }
  };

  const tryLive = async (question: string) => {
    const turn = ++latest.current;
    setShown({ state: "loading", question, live: true });
    result.current?.scrollIntoView({ block: "start" });
    const said = await askLive(question);
    // With no live answer, a recorded one is better than nothing, if there is one.
    const recorded = said.live ? null : await askQuestion(question).catch(() => null);
    if (turn !== latest.current) return;
    setShown(said.live ? { state: "live", question, answer: said } : { state: "not-live", question, message: said.message, answer: recorded });
  };

  // The first recorded question is open to begin with, so the page never starts empty.
  const opened = useRef(false);
  useEffect(() => {
    if (list.state !== "ready" || opened.current || !list.data[0]) return;
    opened.current = true;
    void ask(list.data[0].question, false);
  }, [list]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (text.trim() && !waiting) void tryLive(text.trim());
  };
  const waiting = shown.state === "loading" && shown.live;
  const current = shown.state === "ready" ? shown.question : "";
  return (
    <>
      <PageTitle title="Ask a question">
        <p>
          Every answer here, recorded or live, comes from {site.summaries} short summaries of rules, written for this project. They are not
          the real rules. Nobody measured how many of the recorded answers are correct.
        </p>
      </PageTitle>
      <p className="mb-7 max-w-[80ch] border-l-[3px] border-bad pl-4">
        On real public documents, the system on my Mac got only {real.correct} of {real.answerable} answers right. It refused{" "}
        {real.refused} of the {real.no_answer} questions it should have refused.{" "}
        <a className="link" href="/results#real">See the real-document result</a>
      </p>
      <div className="grid items-start gap-x-14 gap-y-9 border-t-2 border-strong pt-6 md:grid-cols-[5fr_8fr]">
        <div>
          <h2 className="mb-2 flex items-center gap-3 text-[1.45rem]">Try it live <Tag kind="live" /></h2>
          <form onSubmit={submit}>
            <label htmlFor="question" className="font-semibold">Your question about lending, insurance, identity checks or data protection in India</label>
            <div className="mt-1.5 flex gap-2">
              <input id="question" name="question" value={text} onChange={(e) => setText(e.target.value)} maxLength={limits.question_characters} autoComplete="off"
                aria-describedby="question-note" className="min-h-11 min-w-0 flex-1 rounded-[3px] border border-soft bg-sheet px-3" />
              <button type="submit" className="btn border-ink bg-ink text-paper disabled:opacity-50" disabled={waiting}>{waiting ? "Asking" : "Ask live"}</button>
            </div>
            <div id="question-note" className="mt-2 grid gap-2">
              <p className="text-[0.95rem]"><strong>Do not type personal details.</strong> Cloudflare processes your question. This site does not store it.</p>
              <AboutTheModel>It can be wrong.</AboutTheModel>
              <HowVisitsAreCounted>You can ask {limits.per_minute} questions a minute and {PER_DAY.questions} a day.</HowVisitsAreCounted>
            </div>
          </form>
          <h2 className="mt-8 flex items-center gap-3 border-b border-strong pb-2 text-[1.45rem]">Recorded questions <Tag kind="recorded" /></h2>
          <p className="pt-2 text-[0.95rem] text-soft">Answered earlier by the model on my Mac.</p>
          {list.state === "loading" && (
            <div className="grid gap-4 pt-4" role="status"><span className="sr-only">Loading the questions</span>
              {Array.from({ length: 9 }, (_, i) => <span key={i} className="skeleton h-5" />)}
            </div>
          )}
          {list.state === "error" && <LoadError what="The list of questions" retry={list.retry} />}
          {list.state === "ready" && (
            <ul className="max-md:max-h-[19rem] max-md:overflow-y-auto md:max-h-[44rem] md:overflow-y-auto" tabIndex={0} aria-label="Recorded questions">
              {list.data.map((q) => (
                <li key={q.id} className="border-b border-rule">
                  <button type="button" onClick={() => void ask(q.question)} aria-pressed={current === q.question}
                    className="w-full px-2 py-2.5 text-left leading-snug hover:bg-wash aria-pressed:bg-wash aria-pressed:font-semibold">
                    {q.question}
                    {q.refused && <span className="block text-[0.95rem] font-normal text-soft">Refused</span>}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div ref={result} className="min-h-[60vh] scroll-mt-4" aria-live="polite">
          {shown.state === "idle"
            ? list.state === "error" ? null : <div className="grid gap-3" aria-hidden="true"><span className="skeleton h-7 w-4/5" /><span className="skeleton h-5" /><span className="skeleton h-5 w-2/3" /></div>
            : <Result shown={shown} retry={() => void ask(shown.question, false)} />}
        </div>
      </div>
    </>
  );
}
