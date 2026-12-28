// Real Lighthouse scores, on its standard phone, from the site on this machine, or at $SITE.
//   node scripts/lighthouse.mjs [runs]     Prints the middle score of the runs for each page.
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import lighthouse, { desktopConfig } from "lighthouse";
import puppeteer from "puppeteer-core";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
const base = process.env.SITE ?? "http://127.0.0.1:8787";
const runs = Number(process.argv[2] ?? 3);
const which = process.argv[3] ?? "phone";
const PAGES = ["/", "/documents", "/documents/loan-1", "/ask", "/results", "/how-it-works"];
const middle = (list) => list.sort((a, b) => a - b)[Math.floor(list.length / 2)];
const browser = await puppeteer.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  headless: true, userDataDir: mkdtempSync(join(tmpdir(), "clauseiq-")), args: ["--no-first-run", "--disable-background-networking"] });
const rows = [];
for (const path of PAGES) {
  const seen = [];
  const failed = new Set();
  for (let i = 0; i < runs; i += 1) {
    const { lhr } = await lighthouse(base + path, { port: Number(new URL(browser.wsEndpoint()).port), logLevel: "error",
      onlyCategories: ["performance", "accessibility", "best-practices", "seo"] }, which === "desktop" ? desktopConfig : undefined);
    seen.push(lhr);
    for (const c of ["accessibility", "best-practices", "seo"]) for (const r of lhr.categories[c].auditRefs) {
      const a = lhr.audits[r.id];
      if (r.weight && a.score !== null && a.score < 1) failed.add(`${a.id}: ${a.details?.items?.[0]?.node?.snippet?.slice(0, 120) ?? a.displayValue ?? ""}`);
    }
  }
  const score = (c) => Math.round(middle(seen.map((l) => l.categories[c].score)) * 100);
  const ms = (a) => Math.round(middle(seen.map((l) => l.audits[a].numericValue)));
  rows.push({ path, performance: score("performance"), accessibility: score("accessibility"), "best-practices": score("best-practices"), seo: score("seo"),
    lowest: Math.round(Math.min(...seen.map((l) => l.categories.performance.score)) * 100), LCP: ms("largest-contentful-paint"), TBT: ms("total-blocking-time"),
    CLS: middle(seen.map((l) => l.audits["cumulative-layout-shift"].numericValue)).toFixed(3) });
  if (failed.size) console.log(path, [...failed]);
}
await browser.close();
console.table(rows);
mkdirSync(join(site, ".build"), { recursive: true });
writeFileSync(join(site, `.build/lighthouse-${which}.json`), JSON.stringify({ runs, rows }, null, 1));
