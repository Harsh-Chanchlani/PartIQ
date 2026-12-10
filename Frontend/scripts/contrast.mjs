#!/usr/bin/env node
/**
 * Contrast check for the "workbench" theme.
 *
 *   npm run contrast            # writes ../Docs/THEME.md, exits 1 if any pair fails
 *
 * Token values are read from src/index.css (@theme), so the check always matches the real colours.
 * PAIRS lists every foreground/background combination the UI actually uses (WCAG 2.1 contrast ratio):
 *   text      ≥ 4.5:1  (all UI text is small/normal size)
 *   control   ≥ 3:1    (control outlines, focus ring, indicators, icons that carry meaning: WCAG 1.4.11)
 * A background written "white/10 over ink" is the translucent layer composited on its base.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(resolve(here, "../src/index.css"), "utf8");
const theme = css.slice(css.indexOf("@theme"), css.indexOf("}", css.indexOf("@theme")));
const TOKENS = Object.fromEntries([...theme.matchAll(/--color-([\w-]+):\s*(#[0-9a-fA-F]{6})/g)].map((m) => [m[1], m[2]]));
TOKENS.white = "#FFFFFF";

const PAIRS = [
  // body text and secondary text
  ["text", "ink", "bg", "Body text, headings on the app background"],
  ["text", "ink", "surface", "Text in cards, tables, inputs, assistant bubbles"],
  ["text", "ink", "sand", "Table header text"],
  ["text", "ink", "sand-soft", "Neutral chips, hover rows"],
  ["text", "ink", "zebra", "Zebra table rows"],
  ["text", "ink", "brand-tint", "User chat bubble, selected rows"],
  ["text", "ink", "copper-tint", "Ask drawer / dialog headers, assistant questions"],
  ["text", "ink", "warn-tint", "Unresolved wire rows"],
  ["text", "ink", "sidebar-text", "Selected mode tab in the header"],
  ["text", "ink-muted", "bg", "Captions, timestamps on the background"],
  ["text", "ink-muted", "surface", "Secondary text in cards"],
  ["text", "ink-muted", "sand-soft", "Secondary text on chips / hover"],
  ["text", "ink-muted", "zebra", "Secondary text in zebra rows"],
  ["text", "ink-muted", "disabled", "Disabled control text"],
  ["text", "ink-muted", "brand-tint", "Secondary text on selected rows"],
  // brand and copper text
  ["text", "brand", "bg", "Links, selected nav text on the background"],
  ["text", "brand", "surface", "Links in cards"],
  ["text", "brand", "brand-tint", "Template mode badge"],
  ["text", "copper-700", "surface", "AI-suggested badge, copper links, uploaded-citation chips"],
  ["text", "copper-700", "bg", "Copper links on the background"],
  ["text", "copper-700", "copper-tint", "Inline page links on hover"],
  ["text", "copper-700", "sand-soft", "Uploaded-citation chip text"],
  // white text on fills
  ["text", "white", "brand", "Primary button"],
  ["text", "white", "brand-hover", "Primary button (hover)"],
  ["text", "white", "copper-700", "Accent button (Upload datasheet)"],
  ["text", "white", "copper-hover", "Accent button (hover)"],
  ["text", "white", "fail", "Solid FAIL chip"],
  ["text", "white", "ink", "Selected sidebar item text"],
  ["text", "white", "white/10 over ink", "Selected sidebar item (translucent highlight)"],
  // on the dark ink sidebar / header
  ["text", "sidebar-text", "ink", "Sidebar and header text"],
  ["text", "sidebar-muted", "ink", "Sidebar secondary text"],
  ["text", "sidebar-text", "white/10 over ink", "Header buttons / sidebar rows on hover, live-model name beside the Reasoning dot"],
  ["text", "copper-400", "ink", "Sidebar error text, active sidebar icon"],
  // status and provenance
  ["text", "pass", "pass-tint", "PASS / Verified / Indexed"],
  ["text", "warn", "warn-tint", "WARN / Processing"],
  ["text", "fail", "fail-tint", "FAIL / errors"],
  ["text", "fail", "surface", "Form error text"],
  ["text", "unknown", "unknown-tint", "UNKNOWN / Not indexed / No relevant passage"],
  ["text", "proposed", "proposed-tint", "AI-proposed badge, AI agent mode"],
  ["text", "unknown", "surface", "Architecture: UNKNOWN — missing <field> text in power cards"],
  ["text", "unknown", "bg", "Architecture: UNKNOWN budget text on rail cards"],
  ["text", "ink", "fail-tint", "Architecture: supply-into-rail-pin flag (FAIL) text"],
  ["text", "ink", "unknown-tint", "Architecture: supply-into-rail-pin flag (UNKNOWN) text"],
  // code blocks
  ["text", "sidebar-text", "ink", "Firmware code (plain)"],
  ["text", "sidebar-muted", "ink", "Firmware comments, punctuation"],
  ["text", "copper-400", "ink", "Firmware keywords"],
  ["text", "brand-tint", "ink", "Firmware strings"],
  ["text", "copper-tint", "ink", "Firmware numbers"],
  // controls and indicators (3:1)
  ["control", "sand-strong", "surface", "Input / checkbox / secondary-button borders"],
  ["control", "sand-strong", "bg", "Control borders on the background"],
  ["control", "copper", "surface", "Focus ring on cards / inputs"],
  ["control", "copper", "bg", "Focus ring on the background"],
  ["control", "copper", "copper-tint", "Focus ring inside drawer headers"],
  ["control", "copper", "sand-soft", "Focus ring on chips"],
  ["control", "copper-400", "ink", "Active sidebar indicator bar, focus on the dark header"],
  ["control", "sidebar-muted", "ink", "Header button / segmented-control outlines"],
  ["control", "brand", "bg", "Primary button edge on the background"],
  ["control", "brand", "surface", "Primary button edge in cards, checkbox accent"],
  ["control", "brand", "sand-soft", "Progress bar on its track"],
  ["control", "copper-400", "ink", "Accent button border in the header"],
  ["control", "copper", "bg", "Key icons (datasheet, upload) on the background"],
  ["control", "copper", "surface", "Key icons in cards, selected React Flow node border"],
  ["control", "pass", "surface", "AI status dot: online (white ring on the header)"],
  ["control", "warn", "surface", "AI status dot: slow / degraded"],
  ["control", "fail", "surface", "AI status dot: offline"],
  ["control", "ink", "surface", "Power wires (React Flow)"],
  ["control", "brand", "surface", "Signal wires (React Flow)"],
  ["control", "ink-muted", "surface", "Ground wires (dashed), edge labels (React Flow)"],
  ["control", "warn", "surface", "Unresolved wires (dashed, React Flow)"],
  ["control", "ink-muted", "sand-soft", "Pin map: hatching on restricted pins"],
  ["control", "copper", "surface", "Block diagram: 5 V domain border, PWM / switched-load lines"],
  ["control", "brand", "surface", "Block diagram: 3.3 V domain border, digital / analog lines, used pins"],
  ["control", "sand-strong", "surface", "Pin map: free pin outline; unknown-voltage block border"],
];

const MIN = { text: 4.5, control: 3 };

function rgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
function resolveColour(spec) {
  const m = /^([\w-]+)\/(\d+) over ([\w-]+)$/.exec(spec);
  if (!m) {
    if (!TOKENS[spec]) throw new Error(`unknown token: ${spec}`);
    return rgb(TOKENS[spec]);
  }
  const [top, base, a] = [resolveColour(m[1]), resolveColour(m[3]), Number(m[2]) / 100];
  return top.map((c, i) => Math.round(c * a + base[i] * (1 - a)));
}
function luminance([r, g, b]) {
  const lin = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}
function ratio(fg, bg) {
  const [a, b] = [luminance(resolveColour(fg)), luminance(resolveColour(bg))];
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

const rows = PAIRS.map(([kind, fg, bg, use]) => {
  const r = ratio(fg, bg);
  return { kind, fg, bg, use, r, ok: r >= MIN[kind] };
});
const failed = rows.filter((x) => !x.ok);
const hex = (t) => t.includes(" over ") ? t : `${t} (${TOKENS[t]})`;

const md = [
  "# Theme: \"workbench\"",
  "",
  "PCB green + copper on warm paper. All colours are design tokens defined once in",
  "`Frontend/src/index.css` (`@theme`; Tailwind v4 turns each `--color-*` into a CSS variable and utilities such as",
  "`bg-brand`, `text-ink-muted`, `border-sand`). Components use token names only, so colours can be tuned in one place.",
  "",
  "## Tokens",
  "",
  "| Token | Value | Role |",
  "|---|---|---|",
  ...[...theme.matchAll(/--color-([\w-]+):\s*(#[0-9a-fA-F]{6});\s*(?:\/\*\s*(.*?)\s*\*\/)?/g)]
    .map((m) => `| \`${m[1]}\` | \`${m[2]}\` | ${m[3] ?? ""} |`),
  "",
  "Rules: body text = ink on bg/surface/sand/tints; secondary = ink-muted; white text only on ink, brand, copper-700",
  "or the solid FAIL chip. Never copper (#B5562F) as small text on light backgrounds; status colours only for check",
  "results and states (always with icon + text); brand green never means \"pass\". Focus: 2px copper ring, 2px offset.",
  "Disabled: ink-muted on `disabled` (no opacity). `sand-soft` (#EFEAE0) was added for hover and neutral chips: on",
  "full `sand`, ink-muted would fall below 4.5:1.",
  "",
  `## Contrast check (\`npm run contrast\`, ${rows.length} pairs, ${failed.length} failing)`,
  "",
  "Text pairs need ≥ 4.5:1; controls and indicators ≥ 3:1 (WCAG 2.1 AA).",
  "",
  "| | Foreground | Background | Ratio | Min | Used for |",
  "|---|---|---|---|---|---|",
  ...rows.map((x) => `| ${x.ok ? "✓" : "✗ FAIL"} | ${hex(x.fg)} | ${hex(x.bg)} | ${x.r.toFixed(2)}:1 | ${MIN[x.kind]}:1 | ${x.use} |`),
  "",
].join("\n");
writeFileSync(resolve(here, "../../Docs/THEME.md"), md);

for (const x of rows) {
  console.log(`${x.ok ? "ok  " : "FAIL"} ${x.r.toFixed(2).padStart(5)}:1 (min ${MIN[x.kind]})  ${x.fg} on ${x.bg}  — ${x.use}`);
}
console.log(`\n${rows.length} pairs checked, ${failed.length} failing. Wrote Docs/THEME.md`);
process.exit(failed.length ? 1 : 0);
