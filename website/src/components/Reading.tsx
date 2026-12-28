import { useCallback, useEffect, useRef, useState } from "react";
import type { Doc } from "../types";
import { Decision, Entries } from "./Entries";
import { PageView } from "./PageView";

const STEP = 720;
const FAILED_STEP = 1500;
const allowsMotion = () => !matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * The example on the home page: each field is marked on the document and entered beside it, and the
 * decision comes last. The finished state is what the page starts from, so it is complete with no
 * script, and it is all that people who prefer less motion ever see.
 */
export function Reading({ doc, children }: { doc: Doc; children: React.ReactNode }) {
  const total = doc.fields.length;
  const decisive = Math.max(0, doc.fields.findIndex((f) => f.status === "fail"));
  const [shown, setShown] = useState(total);
  const [now, setNow] = useState(decisive);
  const [playing, setPlaying] = useState(false);
  const [armed, setArmed] = useState(true);
  const [decided, setDecided] = useState(true);
  const area = useRef<HTMLDivElement>(null);

  const play = useCallback(() => {
    setShown(0);
    setDecided(false);
    setPlaying(true);
  }, []);

  useEffect(() => {
    setArmed(false);
    if (!allowsMotion() || !area.current) return;
    setShown(0);
    setDecided(false);
    const watch = new IntersectionObserver((seen) => {
      if (!seen[0]?.isIntersecting) return;
      watch.disconnect();
      play();
    }, { threshold: 0.25 });
    watch.observe(area.current);
    return () => watch.disconnect();
  }, [play]);

  useEffect(() => {
    if (!playing) return;
    if (shown === total) {
      const last = setTimeout(() => {
        setPlaying(false);
        setDecided(true);
        setNow(decisive);
      }, STEP);
      return () => clearTimeout(last);
    }
    const wait = shown === 0 ? 250 : doc.fields[shown - 1]?.status === "fail" ? FAILED_STEP : STEP;
    const next = setTimeout(() => {
      setNow(shown);
      setShown(shown + 1);
    }, wait);
    return () => clearTimeout(next);
  }, [playing, shown, total, decisive, doc.fields]);

  const pick = (index: number) => {
    setPlaying(false);
    setShown(total);
    setDecided(true);
    setNow(index);
  };
  const field = shown > 0 ? (doc.fields[now] ?? null) : null;
  const paused = !playing && !decided;
  return (
    <div data-armed={armed}>
      <div ref={area} className="grid gap-x-10 border-t-2 border-strong pt-5 md:grid-cols-[10fr_12fr]">
        <div>
          <PageView doc={doc} page={1} field={field} crop eager
            srcSet={`/pages/${doc.slug}-1-medium.webp 800w, /pages/${doc.slug}-1.webp 1400w`} />
          <div className="mt-3 flex items-center gap-4">
            <button type="button" className="btn" onClick={() => (playing ? setPlaying(false) : paused && shown > 0 ? setPlaying(true) : play())}>
              {playing ? "Pause" : paused && shown > 0 ? "Continue" : "Replay"}
            </button>
            <p className="text-[0.95rem] text-soft">{field ? `Field ${now + 1} of ${total}: ${field.label}` : "Reading the form"}</p>
          </div>
        </div>
        <div className="mt-5 md:mt-0">
          <Entries fields={doc.fields} now={field ? now : null} pick={pick} shown={shown} />
          <Decision doc={doc} shown={decided} />
          {children}
        </div>
      </div>
    </div>
  );
}
