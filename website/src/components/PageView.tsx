import { useEffect, useRef, useState } from "react";
import type { Doc, Field } from "../types";

export const toneOf = (field: Field): string => (!field.correct ? "wrong" : field.status === "fail" ? "review" : "plain");

/** The marked line, with a little room around it. Only drawn when the position is known. */
function Mark({ field }: { field: Field }) {
  if (!field.box) return null;
  const [x, y, w, h] = field.box as [number, number, number, number];
  return (
    <span className="page-mark" data-tone={toneOf(field)}
      style={{ left: `${x - 0.8}%`, top: `${y - 0.35}%`, width: `${w + 1.6}%`, height: `${h + 0.7}%` }} />
  );
}

type Props = {
  doc: Pick<Doc, "slug" | "title" | "ratio">;
  page: number;
  field: Field | null;
  /** On a phone, zoom to the part of the page that holds the print. */
  zoomOnPhone?: boolean;
  /** Show only the top of the page, where the print is. */
  crop?: boolean;
  srcSet?: string;
  eager?: boolean;
};

export function PageView({ doc, page, field, zoomOnPhone = true, crop, srcSet, eager }: Props) {
  const frame = useRef<HTMLButtonElement>(null);
  const sheet = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  const shown = field?.box && field.page === page ? field : null;
  const top = shown?.box?.[1] ?? 0;

  // On a phone the window is shorter than the page, so slide the page to the marked line.
  useEffect(() => {
    const place = () => {
      if (!frame.current || !sheet.current) return;
      const seen = frame.current.clientHeight;
      const all = sheet.current.clientHeight;
      const small = matchMedia("(width < 52rem)").matches;
      const slide = small ? Math.max(0, Math.min(all - seen, (all * top) / 100 - seen / 2)) : 0;
      sheet.current.style.transform = slide ? `translateY(${-slide}px)` : "";
    };
    place();
    addEventListener("resize", place);
    return () => removeEventListener("resize", place);
  }, [top, page]);

  const alt = `Page ${page} of a made-up document, marked SYNTHETIC. ${doc.title}. Names of companies and identity numbers are covered.`;
  return (
    <>
      <button ref={frame} type="button" className="page-window cursor-zoom-in" data-zoomed={zoomOnPhone} data-crop={crop}
        onClick={() => setOpen(true)} aria-label={`Enlarge page ${page}`}>
        <span ref={sheet} className="page-sheet">
          <img src={`/pages/${doc.slug}-${page}.webp`} srcSet={srcSet} sizes={srcSet ? "(width < 52rem) 165vw, 540px" : undefined}
            width={1400} height={Math.round(1400 * doc.ratio)} alt={alt} loading={eager ? "eager" : "lazy"} decoding={eager ? "sync" : "async"} />
          {shown && <Mark field={shown} />}
        </span>
        <span className="page-tag" aria-hidden="true">Synthetic</span>
      </button>
      {open && <Viewer doc={doc} page={page} field={shown} alt={alt} close={() => setOpen(false)} />}
    </>
  );
}

const ZOOMS = [1, 1.5, 2, 3];

function Viewer({ doc, page, field, alt, close }: { doc: Props["doc"]; page: number; field: Field | null; alt: string; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(0);

  useEffect(() => {
    dialog.current?.showModal();
    setZoom(innerWidth < 700 ? 2 : 0);
    document.documentElement.style.overflow = "hidden";
    return () => {
      document.documentElement.style.overflow = "";
    };
  }, []);

  // Keep the marked line, or the same part of the page, in view when the size changes.
  useEffect(() => {
    const box = scroller.current;
    if (!box) return;
    const line = field?.box;
    box.scrollTop = line ? (box.scrollHeight * (line[1] ?? 0)) / 100 - box.clientHeight / 2 : 0;
    box.scrollLeft = zoom ? box.scrollWidth * 0.05 : 0;
  }, [zoom, field]);

  const change = (by: number) => setZoom((z) => Math.max(0, Math.min(ZOOMS.length - 1, z + by)));
  return (
    <dialog ref={dialog} className="viewer" onClose={close} aria-label={`${doc.title}, page ${page}`}>
      <div className="flex flex-wrap items-center gap-2 border-b border-rule px-[18px] py-2.5">
        <p className="mr-auto min-w-0 truncate max-md:hidden">{doc.title}, page {page}</p>
        <button type="button" className="btn disabled:opacity-40" onClick={() => change(-1)} disabled={zoom === 0}>Smaller</button>
        <button type="button" className="btn disabled:opacity-40" onClick={() => change(1)} disabled={zoom === ZOOMS.length - 1}>Larger</button>
        <button type="button" className="btn ml-auto md:ml-0" onClick={() => dialog.current?.close()}>Close</button>
      </div>
      <div ref={scroller} className="min-h-0 flex-1 overflow-auto p-3" tabIndex={0} role="region" aria-label="Enlarged page. Scroll to move around it.">
        <span className="page-sheet mx-auto border border-rule" style={{ width: `calc(min(100%, 900px) * ${ZOOMS[zoom]})` }}>
          <img src={`/pages/${doc.slug}-${page}.webp`} width={1400} height={Math.round(1400 * doc.ratio)} alt={alt} />
          {field && <Mark field={field} />}
        </span>
      </div>
    </dialog>
  );
}
