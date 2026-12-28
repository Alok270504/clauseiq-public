// Writes the finished HTML for every page, copies the page images, and refuses to leave anything
// in dist that publish.json does not list.
import { createHash } from "node:crypto";
import { copyFileSync, mkdirSync, readdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = join(site, "dist");
const { pages, render } = await import(pathToFileURL(join(site, ".build/prerender.js")).href);
const publish = JSON.parse(readFileSync(join(site, "publish.json"), "utf8"));
const manifest = JSON.parse(readFileSync(join(dist, ".vite/manifest.json"), "utf8"));
const entry = manifest["src/client.tsx"];
const fonts = (entry.assets ?? []).filter((f) => f.endsWith(".woff2"));

// Runs before the first paint, so the right colours are there from the start.
const early = `(function(d){var t;try{t=localStorage.getItem("theme")}catch(e){}d.dataset.theme=t==="dark"||t==="light"?t:matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light";if(matchMedia("(prefers-reduced-motion: no-preference)").matches)d.dataset.motion="ok"})(document.documentElement)`;
const hash = createHash("sha256").update(early).digest("base64");
const text = (s) => s.replaceAll("&", "&amp;").replaceAll('"', "&quot;").replaceAll("<", "&lt;");

for (const { path, file, title, description } of pages) {
  const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${text(title)}</title>
<meta name="description" content="${text(description)}">
<meta name="theme-color" content="#f7f5f0" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#11161b" media="(prefers-color-scheme: dark)">
<script>${early}</script>
${fonts.map((f) => `<link rel="preload" href="/${f}" as="font" type="font/woff2" crossorigin>`).join("\n")}
<link rel="stylesheet" href="/${entry.css[0]}">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<script type="module" src="/${entry.file}"></script>
</head>
<body><div id="root">${render(path)}</div></body>
</html>
`;
  mkdirSync(dirname(join(dist, file)), { recursive: true });
  writeFileSync(join(dist, file), html);
}

writeFileSync(join(dist, "_headers"), `/*
  Content-Security-Policy: default-src 'none'; script-src 'self' 'sha256-${hash}'; style-src 'self' 'unsafe-inline'; img-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'
  X-Content-Type-Options: nosniff
  Referrer-Policy: no-referrer
  Permissions-Policy: camera=(), microphone=(), geolocation=()
  Strict-Transport-Security: max-age=31536000
/assets/*
  Cache-Control: public, max-age=31536000, immutable
/pages/*
  Cache-Control: public, max-age=86400
`);

// The allowlist, spelled out: {slug} for each document, {hash} for the build's fingerprint.
const slugs = publish.documents.map((d) => d.slug);
const listed = publish.publish.files.flatMap((f) => (f.includes("{slug}") ? slugs.map((s) => f.replace("{slug}", s)) : [f]));
listed.push(...publish.publish.second_pages.map((s) => `pages/${s}-2.webp`));
const allowed = listed.map((f) => new RegExp(`^${f.replace(/[.*+?^$()|[\]\\]/g, "\\$&").replace("{hash}", "[\\w-]{8}")}$`));

mkdirSync(join(dist, "pages"), { recursive: true });
for (const f of listed.filter((f) => f.startsWith("pages/"))) copyFileSync(join(site, "content", f), join(dist, f));
// The build's own notes are not part of the site.
mkdirSync(join(site, ".build"), { recursive: true });
renameSync(join(dist, ".vite"), join(site, `.build/vite-${Date.now()}`));

const files = readdirSync(dist, { recursive: true, withFileTypes: true }).filter((e) => e.isFile())
  .map((e) => relative(dist, join(e.parentPath, e.name))).sort();
const extra = files.filter((f) => !allowed.some((a) => a.test(f)));
const absent = allowed.filter((a) => !files.some((f) => a.test(f)));
if (extra.length || absent.length) {
  console.error("Not on the allowlist:", extra, "\nListed but missing:", absent.map(String));
  process.exit(1);
}
console.log(`${files.length} files in dist, all on the allowlist`);
