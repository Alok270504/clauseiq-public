// Uses the running site the way a visitor would, in a real browser. Each line is one check.
import { mkdirSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
const base = process.env.SITE ?? "http://127.0.0.1:8787";
const PATHS = ["/", "/documents", "/documents/loan-1", "/documents/loan-3", "/documents/identity-3", "/ask", "/results", "/how-it-works", "/nope"];
mkdirSync(join(site, "shots"), { recursive: true });
const browser = await puppeteer.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true,
  userDataDir: mkdtempSync(join(tmpdir(), "clauseiq-")), args: ["--no-first-run", "--disable-background-networking"] });
const PHONE = { width: 390, height: 844, deviceScaleFactor: 2, isMobile: true, hasTouch: true };
const DESK = { width: 1360, height: 900 };
let passed = 0;
const failed = [];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function check(name, viewport, path, run, { motion = "reduce", theme = "light", js = true, before } = {}) {
  const context = await browser.createBrowserContext();
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  try {
    await page.setViewport(viewport);
    await page.setJavaScriptEnabled(js);
    await page.emulateMediaFeatures([{ name: "prefers-reduced-motion", value: motion }, { name: "prefers-color-scheme", value: theme }]);
    await before?.(page);
    await page.goto(base + path, { waitUntil: "networkidle0" });
    const problem = await run(page);
    if (problem || errors.length) failed.push(`${name}: ${problem || errors[0]}`);
    else passed += 1;
  } catch (e) {
    failed.push(`${name}: ${e.message.split("\n")[0]}`);
  }
  await context.close();
}
const text = (page, selector) => page.$eval(selector, (e) => e.innerText);
const click = (page, words) => page.evaluate((w) => { const b = [...document.querySelectorAll("button")].find((x) => x.innerText.trim() === w); if (!b) throw new Error(`no button ${w}`); b.click(); }, words);
const shown = (page) => page.$$eval(".entries td.val .later", (c) => c.filter((e) => e.dataset.shown === "true").length);
/** A stand-in for the live models, so that these checks use none of the day's units. */
const stand = (reply) => async (page) => {
  await page.setRequestInterception(true);
  page.on("request", (r) => (!r.url().includes("/api/live/") ? r.continue()
    : reply === null ? r.abort() : r.respond({ status: reply.live ? 200 : 429, contentType: "application/json", body: JSON.stringify(reply) })));
};
const EXCERPTS = [1, 2].map((n) => ({ id: `x#${n}`, title: `Summary ${n}`, topic: "RBI", text: [`Text ${n}.`], similarity: 0.7, cited: n === 2 }));
const ANSWER = { live: true, found: true, answer: "No, <b>not</b> without consent.", refused_by: null, excerpts: EXCERPTS, units: 1 };
const NO_ANSWER = { ...ANSWER, found: false, answer: "", refused_by: "model" };
const CAP = { live: false, reason: "daily_cap", message: "The live models have reached today’s limit." };
const PAGE = { live: true, slug: "claim-1", units: 1, fields: [["insured_name", "Bakhshi Bath"], ["policy_number", ".....5034"], ["claim_number", "99995324"], ["claim_amount", "Rs. 3,81,301"], ["nominee_name", ""], ["hospital_or_garage", "A Hospital"], ["ifsc_code", "COVERED"]].map(([name, live]) => ({ name, live })) };
const askNow = async (page, words) => { await page.type("#question", words); await page.keyboard.press("Enter"); await wait(700); return text(page, "main"); };
const block = (page) => page.setRequestInterception(true).then(() => page.on("request", (r) => (r.url().includes("/api/") ? r.abort() : r.continue())));

await Promise.all([
  check("the example plays, field by field, then decides", DESK, "/", async (page) => {
    const seen = [];
    for (let i = 0; i < 8; i += 1) { seen.push(await shown(page)); await wait(1450); }
    const rising = seen.every((n, i) => !i || n >= seen[i - 1]);
    if (!rising || seen[0] > 4 || seen.at(-1) !== 10) return `fields shown over time: ${seen}`;
    return (await page.$eval(".decision", (e) => e.dataset.tone)) === "review" ? "" : "no decision at the end";
  }, { motion: "no-preference" }),
  check("the example can be paused and continued", DESK, "/", async (page) => {
    await wait(900); await click(page, "Pause"); const a = await shown(page); await wait(1700); const b = await shown(page);
    if (a !== b) return "it kept going";
    await click(page, "Continue"); await wait(1700);
    return (await shown(page)) > b ? "" : "it did not go on";
  }, { motion: "no-preference" }),
  check("nothing moves for people who prefer less motion", DESK, "/", async (page) => ((await shown(page)) === 10 && (await page.$(".decision[data-tone=review]")) ? "" : "it was not finished at once")),
  check("the home page is complete without JavaScript", PHONE, "/", async (page) => {
    const words = await text(page, "body");
    return ["Rs. 40,464", "Sent to review", "14 of 30"].every((w) => words.includes(w)) ? "" : "something is missing";
  }, { js: false }),
  check("choosing a field moves the mark to its line", DESK, "/documents/loan-1", async (page) => {
    const at = () => page.$eval(".page-mark", (e) => e.style.top);
    const first = await at(); await click(page, "Borrower"); const second = await at();
    return first !== second ? "" : "the mark stayed where it was";
  }),
  check("a scan has no mark, and says why", DESK, "/documents/loan-3", async (page) => {
    if (await page.$(".page-mark")) return "there is a mark";
    return (await text(page, "main")).includes("did not record where each field is") ? "" : "it does not say why";
  }),
  check("a page can be enlarged on a phone, and closed again", PHONE, "/documents/claim-1", async (page) => {
    await page.tap(".page-window"); await wait(400);
    const size = await page.$eval("dialog.viewer img", (i) => i.getBoundingClientRect().width);
    const seen = await page.$eval("dialog.viewer .page-mark", (e) => { const r = e.getBoundingClientRect(); return r.top > 60 && r.bottom < innerHeight; });
    await page.screenshot({ path: join(site, "shots/enlarged-phone.png") });
    await click(page, "Larger"); await wait(100);
    const more = await page.$eval("dialog.viewer img", (i) => i.getBoundingClientRect().width);
    await click(page, "Close"); await wait(200);
    if (size < 700 || more <= size) return `the page was ${size}px wide, then ${more}px`;
    if (!seen) return "the marked line was out of view";
    return (await page.$("dialog.viewer")) ? "it did not close" : "";
  }),
  check("the enlarged page works from the keyboard", DESK, "/documents/claim-1", async (page) => {
    await page.focus(".page-window"); await page.keyboard.press("Enter"); await wait(300);
    if (!(await page.$("dialog.viewer[open]"))) return "Enter did not open it";
    await page.keyboard.press("Escape"); await wait(300);
    if (await page.$("dialog.viewer")) return "Escape did not close it";
    return (await page.evaluate(() => document.activeElement?.className ?? "")).includes("page-window") ? "" : "focus was lost";
  }),
  check("the first Tab offers a way past the menu", DESK, "/results", async (page) => {
    await page.keyboard.press("Tab");
    return page.evaluate(() => { const e = document.activeElement; const r = e.getBoundingClientRect(); return e.getAttribute("href") === "#main" && r.top >= 0 ? "" : "it is not shown"; });
  }),
  check("the documents can be narrowed down, and an empty result says so", DESK, "/documents", async (page) => {
    const count = () => page.$$eval("main li", (l) => l.length);
    if ((await count()) !== 12) return "there are not 12";
    await click(page, "Approved, but wrong"); if ((await count()) !== 3) return "there are not 3 wrong approvals";
    await click(page, "Address proof"); if (!(await text(page, "main")).includes("match both choices")) return "nothing is said when nothing matches";
    await click(page, "Show all of them"); return (await count()) === 12 ? "" : "they did not come back";
  }),
  check("visitors are told what to expect before they type", PHONE, "/ask", async (page) => {
    const words = await text(page, "#question-note");
    const missing = ["Do not type personal details", "Cloudflare processes your question", "does not store it", "pretrained", "not the model I tested", "published scores do not apply", "secret key, and deletes it every day"].filter((w) => !words.includes(w));
    return missing.length ? `missing: ${missing}` : "";
  }),
  check("a live answer is marked Live, with its source and its limits", PHONE, "/ask", async (page) => {
    const words = await askNow(page, "Can an app raise my limit?");
    if (!words.includes("No, <b>not</b> without consent.")) return "the answer is missing, or was treated as HTML";
    if ((await text(page, "main article .tag")) !== "Live") return "it is not marked Live";
    if (!words.includes("Source: [2] Summary 2")) return "there is no source";
    if ((await page.$$eval("main article details", (d) => d.map((e) => e.open).join())) !== "false,true") return "the text it used is not the one that is open";
    return words.includes("Based on short summaries written for this project. They may be incomplete or out of date. Not legal advice.") ? "" : "there is no warning";
  }, { before: stand(ANSWER) }),
  check("a live refusal reads as a refusal", DESK, "/ask", async (page) => ((await askNow(page, "What is the fine?")).includes("Refused: no answer in the summaries") ? "" : "it is not clear"), { before: stand(NO_ANSWER) }),
  check("at the daily limit, a recorded question gets its recorded answer", DESK, "/ask", async (page) => {
    const words = await askNow(page, "is a pan card acceptable as proof of address");
    if (!words.includes("reached today’s limit") || !words.includes("here is the recorded answer")) return "it does not say what happened";
    return (await text(page, "main article .tag")) === "Recorded" && words.includes("The text the model was given") ? "" : "the recorded answer is missing or not marked";
  }, { before: stand(CAP) }),
  check("at the daily limit, any other question is pointed to the recorded ones", PHONE, "/ask", async (page) => {
    const words = await askNow(page, "Will my loan be approved?");
    if (await page.$("main article")) return "it showed an answer to something else";
    return words.includes("reached today’s limit") && words.includes("36 recorded questions still work") ? "" : "it does not help";
  }, { before: stand(CAP) }),
  check("when the live model cannot be reached, the recorded answers still work", DESK, "/ask", async (page) => {
    if (!(await askNow(page, "Will my loan be approved?")).includes("could not be reached")) return "it does not say so";
    await click(page, "How often must a bank refresh KYC records for a high risk customer?"); await wait(500);
    return (await text(page, "main article")).includes("every two years") ? "" : "the recorded answer did not open";
  }, { before: stand(null) }),
  check("a recorded refusal reads as a refusal", DESK, "/ask", async (page) => {
    await page.evaluate(() => [...document.querySelectorAll("main li button")].find((b) => b.innerText.startsWith("What is the capital of France?")).click()); await wait(500);
    return (await text(page, "main article")).includes("Refused: not enough evidence") ? "" : "it is not clear";
  }),
  check("typed text is shown as text, never run", DESK, "/ask", async (page) => {
    const words = await askNow(page, "<img src=x onerror=document.title='bad'>");
    if (!words.includes("<img src=x")) return "the question is not shown as it was typed";
    return (await page.title()) === "bad" || (await page.$("main article img, main img")) ? "it became part of the page" : "";
  }, { before: stand(NO_ANSWER) }),
  check("a live reading shows each field beside the recorded one, and names what is wrong", PHONE, "/documents/claim-1", async (page) => {
    await click(page, "Read this page live"); await page.waitForSelector(".live-entries");
    const rows = await page.$$eval(".live-entries tbody tr", (r) => Object.fromEntries(r.map((e) => [e.querySelector("th").innerText.trim(), e.querySelector("td:last-child").innerText.trim()])));
    const want = { "Insured person": "Same", "Policy number": "Same", "Claim number": "Made up: it is covered", "Amount claimed": "Wrong: the page says Rs. 3,81,300", Nominee: "Right, where the recorded run was wrong", "Hospital or garage": "Made up: it is covered", "IFSC code": "Covered on the page" };
    const off = Object.entries(want).filter(([k, v]) => rows[k] !== v); return off.length ? JSON.stringify(off.map(([k]) => [k, rows[k]])) : "";
  }, { before: stand(PAGE) }),
  check("at the daily limit, a page says so and keeps its recorded fields", PHONE, "/documents/claim-1", async (page) => {
    await click(page, "Read this page live"); await wait(400); const words = await text(page, "main");
    return words.includes("reached today’s limit") && words.includes("recorded fields above are not affected") && words.includes("Approved, but wrong") ? "" : "it is not clear";
  }, { before: stand(CAP) }),
  check("nothing live runs until it is asked for", DESK, "/documents/claim-1", async (page) => {
    const urls = await page.evaluate(() => performance.getEntriesByType("resource").map((r) => r.name)); return urls.some((u) => u.includes("/api/live/")) ? "a live request was sent on its own" : "";
  }),
  ...["/documents", "/documents/loan-1", "/ask", "/results"].map((path) =>
    check(`${path} says so when the connection fails`, PHONE, path, async (page) => ((await text(page, "main")).includes("did not load") && (await page.$("[role=alert] button")) ? "" : "no message"), { before: block })),
  check("the colours can be switched, and the choice is kept", DESK, "/", async (page) => {
    const theme = () => page.evaluate(() => document.documentElement.dataset.theme);
    const first = await theme(); await page.evaluate(() => document.querySelector("header button").click()); const second = await theme();
    await page.goto(`${base}/results`); return first === "light" && second === "dark" && (await theme()) === "dark" ? "" : `${first}, ${second}, ${await theme()}`;
  }),
  check("nothing is loaded from anywhere else, and no cookie is set", DESK, "/ask", async (page) => {
    const urls = await page.evaluate(() => performance.getEntriesByType("resource").map((r) => r.name));
    const other = urls.filter((u) => !u.startsWith(base)); return other.length || (await page.cookies()).length ? `${other}` : "";
  }),
]);
for (const width of [320, 360, 768, 1024, 1920]) {
  await Promise.all(PATHS.map((path) => check(`${path} fits a ${width}px screen`, { width, height: 800, isMobile: width < 700, hasTouch: width < 700 }, path,
    async (page) => { const over = await page.evaluate((w) => document.documentElement.scrollWidth - w, width); return over > 0 ? `${over}px too wide` : ""; })));
}
await browser.close();
console.log(`${passed} browser checks passed, ${failed.length} failed`);
failed.forEach((f) => console.log("  " + f));
process.exit(failed.length ? 1 : 0);
