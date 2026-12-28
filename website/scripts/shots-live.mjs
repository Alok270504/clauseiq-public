// Pictures of the live parts, on a desktop and a phone, with real replies from the site on this
// machine. Uses about 60 of the day's units. The last two show what a visitor sees at the limit.
//   node scripts/shots-live.mjs
import { mkdirSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
const base = process.env.SITE ?? "http://127.0.0.1:8787";
const SCREENS = { desktop: { width: 1360, height: 900 }, phone: { width: 390, height: 844, deviceScaleFactor: 2, isMobile: true, hasTouch: true } };
const CAP = { status: 429, contentType: "application/json", body: JSON.stringify({ live: false, reason: "daily_cap", message: "The live models have reached today’s limit. It starts again at midnight UTC, 5:30 am in India." }) };
mkdirSync(join(site, "shots"), { recursive: true });
const browser = await puppeteer.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  headless: true, userDataDir: mkdtempSync(join(tmpdir(), "clauseiq-")), args: ["--no-first-run", "--disable-background-networking"] });
const said = [];
const press = (page, words) => page.evaluate((w) => [...document.querySelectorAll("button")].find((b) => b.innerText.trim() === w).click(), words);
const question = (words) => async (page) => {
  await page.type("#question", words);
  await press(page, "Ask live");
  await page.waitForFunction(() => /Not legal advice|No live answer/.test(document.querySelector("main").innerText), { timeout: 40_000 });
};
const reading = async (page) => {
  await press(page, "Read this page live");
  await page.waitForFunction(() => document.querySelector(".live-entries, [role=alert]"), { timeout: 40_000 });
};
const STATES = [
  ["live-answer", "/ask", question("Can a lending app raise my credit limit on its own?")], ["live-refusal", "/ask", question("What credit score do I need to get a personal loan?")],
  ["live-page", "/documents/claim-1", reading],
  ["limit-answer", "/ask", question("Is a PAN card acceptable as proof of address?"), CAP], ["limit-page", "/documents/claim-1", reading, CAP],
];
let visitor = 0;
for (const [screen, viewport] of Object.entries(SCREENS)) {
  await Promise.all(STATES.map(async ([name, path, act, stand]) => {
    const page = await browser.newPage();
    page.on("pageerror", (e) => said.push(`${name}: ${e}`));
    await page.setViewport(viewport);
    await page.emulateMediaFeatures([{ name: "prefers-color-scheme", value: "light" }, { name: "prefers-reduced-motion", value: "reduce" }]);
    await page.setRequestInterception(true);
    const from = `198.51.102.${(visitor += 1)}`;
    page.on("request", (r) => (!r.url().includes("/api/live/") ? r.continue() : stand ? r.respond(stand) : r.continue({ headers: { ...r.headers(), "cf-connecting-ip": from } })));
    await page.goto(base + path, { waitUntil: "networkidle0" });
    await act(page);
    await new Promise((r) => setTimeout(r, 300));
    const wide = await page.evaluate((w) => document.documentElement.scrollWidth - w, viewport.width);
    if (wide > 0) said.push(`${name} on ${screen} is ${wide}px too wide`);
    await page.screenshot({ path: join(site, `shots/${name}-${screen}.png`), fullPage: true });
    await page.close();
  }));
}
await browser.close();
console.log(said.length ? said.join("\n") : "10 pictures, no errors, and nothing wider than the screen");
process.exit(said.length ? 1 : 0);
