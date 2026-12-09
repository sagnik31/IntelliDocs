import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { COLORS, THEMES, channels, contrast, outlinePairs, tailwindColors, textPairs, themeCss } from "./tokens.js";

test("light and dark define the same names", () => {
  assert.deepEqual(Object.keys(COLORS.dark).sort(), Object.keys(COLORS.light).sort());
});

test("every text and background pair meets 4.5:1 in both themes", () => {
  for (const theme of THEMES) {
    for (const [text, bg] of textPairs()) {
      const ratio = contrast(COLORS[theme][text], COLORS[theme][bg]);
      assert.ok(ratio >= 4.5, `${theme}: ${text} on ${bg} is ${ratio.toFixed(2)}:1`);
    }
  }
});

test("control outlines and the focus ring meet 3:1 in both themes", () => {
  for (const theme of THEMES) {
    for (const [line, bg] of outlinePairs()) {
      const ratio = contrast(COLORS[theme][line], COLORS[theme][bg]);
      assert.ok(ratio >= 3, `${theme}: ${line} on ${bg} is ${ratio.toFixed(2)}:1`);
    }
  }
});

test("the contrast formula matches known values", () => {
  assert.equal(contrast("#000000", "#ffffff").toFixed(1), "21.0");
  assert.equal(contrast("#ffffff", "#ffffff"), 1);
});

test("channels are what Tailwind's alpha value needs", () => {
  assert.equal(channels("#1e3a8a"), "30 58 138");
});

test("the stylesheet sets every token in each theme block", () => {
  const css = themeCss();
  const blocks = css.split("\n");
  assert.equal(blocks.length, 3);
  for (const b of blocks) {
    for (const name of Object.keys(COLORS.light)) assert.ok(b.includes(`--color-${name}:`), name);
  }
  assert.match(blocks[1], /prefers-color-scheme: dark/);
  assert.match(blocks[2], /data-theme="dark"/);
});

test("tailwind gets every token and no palette", () => {
  const colors = tailwindColors();
  for (const name of Object.keys(COLORS.light)) assert.match(colors[name], /var\(--color-/);
  assert.equal(colors.slate, undefined);
});

// Components and pages use the semantic names only: a raw palette class
// would ignore the theme.
const RAW = /\b(?:bg|text|border|ring|divide|outline|from|to|fill|stroke)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|white|black)\b/;

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    return statSync(p).isDirectory() ? files(p) : p.endsWith(".jsx") || p.endsWith(".js") ? [p] : [];
  });
}

test("no source file uses a raw palette class", () => {
  const dir = new URL(".", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
  const src = join(dir, "..");
  const found = [];
  for (const f of files(src)) {
    if (f.endsWith(".test.js")) continue;
    readFileSync(f, "utf8")
      .split("\n")
      .forEach((line, i) => {
        if (RAW.test(line)) found.push(`${f}:${i + 1}: ${line.trim()}`);
      });
  }
  assert.deepEqual(found, []);
});
