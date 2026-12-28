// Turns the 15 summaries into numbers for the live search, with the model that visitors' questions
// go through. Uses about 25 of the day's free units, and needs a Cloudflare login.
//   node scripts/embed.mjs
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { getPlatformProxy } from "wrangler";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (name) => JSON.parse(readFileSync(join(site, name), "utf8"));
const { models, search } = read("live/settings.json");
const words = (s) => `${s.title}\n${s.text.join("\n")}`;
const summaries = read("content/summaries.json");
const { env, dispose } = await getPlatformProxy({ configPath: join(site, "scripts/models.wrangler.jsonc"), persist: false });
const chunks = [];
let tokens = 0;
for (let i = 0; i < summaries.length; i += 10) {
  const part = summaries.slice(i, i + 10);
  const said = await env.AI.run(models.search.id, { text: part.map(words), pooling: search.pooling });
  tokens += said.usage?.prompt_tokens ?? 0;
  part.forEach((s, k) => chunks.push({ id: s.id, sha256: createHash("sha256").update(words(s)).digest("hex"), vector: said.data[k].map((x) => Number(x.toFixed(5))) }));
}
await dispose();
writeFileSync(join(site, "live/vectors.json"), `${JSON.stringify({ model: models.search.id, pooling: search.pooling, size: chunks[0].vector.length, chunks })}\n`);
console.log(`${chunks.length} parts, ${chunks[0].vector.length} numbers each, ${tokens} tokens`);
process.exit(0);
