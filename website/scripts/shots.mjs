// Pictures of every page on a desktop and a phone, from the site on this machine, or at $SITE.
//   node scripts/shots.mjs [light|dark] [name ...]
import { mkdirSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
const base = process.env.SITE ?? "http://127.0.0.1:8787";
const [theme = "light", ...only] = process.argv.slice(2);
const PAGES = { home: "/", documents: "/documents", document: "/documents/loan-1", "document-wrong": "/documents/claim-1",
  "document-scan": "/documents/loan-3", ask: "/ask", results: "/results", "how-it-works": "/how-it-works", missing: "/nothing-here" };
const SCREENS = { desktop: { width: 1360, height: 900 }, phone: { width: 390, height: 844, deviceScaleFactor: 2, isMobile: true, hasTouch: true } };
mkdirSync(join(site, "shots"), { recursive: true });
const browser = await puppeteer.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  headless: true, userDataDir: mkdtempSync(join(tmpdir(), "clauseiq-")), args: ["--no-first-run", "--disable-background-networking"] });
let bad = 0;
for (const [screen, viewport] of Object.entries(SCREENS)) {
  await Promise.all(Object.entries(PAGES).filter(([n]) => !only.length || only.includes(n)).map(async ([name, path]) => {
    const page = await browser.newPage();
    const said = [];
    page.on("console", (m) => ["error", "warn"].includes(m.type()) && said.push(m.text()));
    page.on("pageerror", (e) => said.push(String(e)));
    await page.setViewport(viewport);
    await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: theme }, { name: "prefers-reduced-motion", value: "reduce" }]);
    await page.goto(base + path, { waitUntil: "networkidle0" });
    await page.evaluate(async () => { document.querySelectorAll("img").forEach((i) => (i.loading = "eager")); await document.fonts.ready;
      await Promise.all([...document.images].map((i) => i.decode().catch(() => {}))); });
    const wide = await page.evaluate((screen) => document.documentElement.scrollWidth - screen, viewport.width);
    if (name === "missing") said.splice(0, said.length, ...said.filter((t) => !t.includes("404")));
    if (wide > 0 || said.length) { bad += 1; console.log(`${name} on ${screen}: ${wide}px too wide`, said.slice(0, 3)); }
    await page.screenshot({ path: join(site, `shots/${name}-${screen}${theme === "dark" ? "-dark" : ""}.png`), fullPage: true });
    await page.close();
  }));
}
await browser.close();
console.log(bad ? `${bad} pages have a problem` : "no console errors, and nothing wider than the screen");
