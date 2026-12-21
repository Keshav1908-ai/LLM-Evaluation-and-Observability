// Copies Monaco's prebuilt AMD bundle into public/ so the editor is served by this app
// (no third-party CDN at runtime). Runs automatically on `npm install` (postinstall).
import { cpSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = join(root, "node_modules", "monaco-editor", "min", "vs");
const dest = join(root, "public", "monaco", "vs");
const pkg = JSON.parse(readFileSync(join(root, "node_modules", "monaco-editor", "package.json"), "utf8"));
const stamp = join(root, "public", "monaco", ".version");

if (!existsSync(src)) {
  console.error("monaco-editor is not installed; skipping copy");
  process.exit(0);
}
if (existsSync(stamp) && readFileSync(stamp, "utf8") === pkg.version) {
  console.log(`monaco ${pkg.version} already in public/monaco`);
  process.exit(0);
}
mkdirSync(dest, { recursive: true });
cpSync(src, dest, { recursive: true });
writeFileSync(stamp, pkg.version);
console.log(`copied monaco ${pkg.version} to public/monaco/vs`);
