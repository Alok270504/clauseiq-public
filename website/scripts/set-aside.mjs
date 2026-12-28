// Moves the last build out of the way. Nothing is deleted, and nothing old can be published.
import { existsSync, mkdirSync, renameSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
if (existsSync(join(site, "dist"))) {
  mkdirSync(join(site, ".build"), { recursive: true });
  renameSync(join(site, "dist"), join(site, `.build/dist-${Date.now()}`));
}
