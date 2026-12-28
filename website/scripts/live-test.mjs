// Asks the site on this machine live questions, or has it read sample pages, and saves what came
// back as it arrives. Each request says it comes from another address, because the limits for one
// visitor apply here too. That only works on this machine: Cloudflare sets the real address itself.
//   node scripts/live-test.mjs questions <file of questions> <file to write>
//   node scripts/live-test.mjs pages <slug,slug,...> <file to write>
import { existsSync, readFileSync, writeFileSync } from "node:fs";
const [what, from, to] = process.argv.slice(2);
const base = process.env.SITE ?? "http://127.0.0.1:8787";
if (!/^http:\/\/127\.0\.0\.1:/.test(base)) throw new Error("only for the site on this machine");
const items = what === "pages" ? from.split(",").map((id) => ({ id, body: { slug: id } }))
  : JSON.parse(readFileSync(from, "utf8")).questions.map((q) => ({ id: q.id, question: q.question, body: { question: q.question } }));
const done = existsSync(to) ? JSON.parse(readFileSync(to, "utf8")) : [];      // an interrupted run goes on, and asks nothing twice
const left = items.filter((i) => !done.some((d) => d.id === i.id));
let turn = done.length;
const next = async () => {
  for (let item = left.shift(); item; item = left.shift()) {
    const at = Date.now();
    const address = `198.51.${what === "pages" ? 100 : 101}.${(turn += 1)}`;
    const response = await fetch(`${base}/api/live/${what === "pages" ? "page" : "ask"}`, { method: "POST", body: JSON.stringify(item.body),
      headers: { "content-type": "application/json", origin: base, "cf-connecting-ip": address } });
    const said = await response.json();
    done.push({ id: item.id, question: item.question, status: response.status, seconds: Number(((Date.now() - at) / 1000).toFixed(1)), ...said });
    writeFileSync(to, `${JSON.stringify([...done].sort((a, b) => items.findIndex((i) => i.id === a.id) - items.findIndex((i) => i.id === b.id)), null, 1)}\n`);
  }
};
await Promise.all([next(), next(), next()]);
console.log(`${done.length} saved, ${done.filter((d) => !d.live).length} without a live result, ${done.reduce((s, d) => s + (d.units ?? 0), 0).toFixed(1)} units`);
