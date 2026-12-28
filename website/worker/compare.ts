/**
 * Compares one value read from a page picture with the one on record. Used for the page a visitor
 * sees and for the test, so both follow the same rules.
 */
export type State = "same" | "different" | "covered" | "invented";

const DOTS = /[•●∙·*]|\.{2,}|(?<![a-z])x{2,}/gi;
const BLANK = /^(null|none|n\/?a|nil|-+|not (applicable|declared|provided|available)|left blank|blank)?$/i;
const COVERED = /^(company )?(name )?covered$/i;

/** The characters that can be read: no dots, currency signs, units or punctuation. */
const visible = (text: string): string =>
  text.replace(DOTS, " ").replace(/\brs\.?|₹|\binr\b/gi, " ").replace(/per ?annum|p\.a\.|\bmonths?\b/gi, " ")
    .toLowerCase().replace(/(\d)[,\s](?=\d)/g, "$1").replace(/[^a-z0-9.]+/g, " ").trim();

/** 11.260 and 11.26 are one number, and so are 2,50,000 and 250000. */
const plain = (text: string): string => {
  const seen = visible(text).replace(/\.(?!\d)/g, " ").replace(/\s+/g, " ").trim();
  return /^\d+(\.\d+)?$/.test(seen) ? String(Number(seen)) : seen.replace(/\./g, " ").replace(/\s+/g, " ").trim();
};

export const isBlank = (text: string | null | undefined): boolean => BLANK.test((text ?? "").trim());
/** Nothing of the value is left to read on the published page. */
export const isCovered = (shown: string): boolean =>
  COVERED.test(shown.trim()) || (/•/.test(shown) && (shown.match(/[a-z0-9]/gi)?.length ?? 0) <= 1);

const saysCovered = (live: string): boolean => COVERED.test(live.trim()) || plain(live) === "";

/**
 * `shown` is what the published page shows, with dots for covered characters. A value given for
 * something covered, or for the covered part of a number, was made up.
 */
export function compare(shown: string | null, live: string | null): State {
  const given = live ?? "";
  if (shown !== null && isCovered(shown)) return isBlank(given) || saysCovered(given) ? "covered" : "invented";
  if (isBlank(shown)) return isBlank(given) || saysCovered(given) ? "same" : "different";
  if (isBlank(given)) return "different";
  const want = plain(shown!);
  const got = plain(given);
  if (want.replaceAll(" ", "") === got.replaceAll(" ", "")) return "same";
  // More digits than the page shows, where the page shows dots, is a guess at what is under them.
  const digits = (t: string) => t.replace(/\D/g, "").length;
  return /•/.test(shown!) && digits(got) > digits(want) ? "invented" : "different";
}
