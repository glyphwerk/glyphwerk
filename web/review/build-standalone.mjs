// Build one self-contained HTML file from index.html, review.js and a cards
// payload, so the workshop opens by double-click from file:// — no server, no
// fetch, no installation.
//
//   node web/review/build-standalone.mjs cards.json review.html
//   node web/review/build-standalone.mjs --demo demo.html
//
// The payload is validated with the same `readCards` the page uses, so a
// broken cards.json fails here instead of silently showing nothing. Game text
// stays in the built file and out of git: only the builder is committed.
//
// Written by an AI agent (DeepSeek); reviewed by a human is pending.

import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { readCards } from "./review.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const SCRIPT_TAG = '<script type="module" src="review.js"></script>';

/** Escape a JSON string so it can sit inside an inline <script> block. */
export function escapeForInlineScript(json) {
  return json
    .replace(/</g, "\\u003c")
    .replace(/>/g, "\\u003e")
    .replace(/\u2028/g, "\\u2028")
    .replace(/\u2029/g, "\\u2029");
}

/**
 * Put the payload and the module source into the page.
 *
 * The payload script comes first and is a classic script: it runs before the
 * module, which is why `load()` never reaches a fetch. The module source keeps
 * its `export` keywords — they are legal in an inline module and simply
 * unimportable, which is what we want.
 */
export function buildStandalone({ html, source, payload }) {
  if (!html.includes(SCRIPT_TAG)) {
    throw new Error(`index.html no longer contains ${SCRIPT_TAG}`);
  }
  if (source.includes("</script")) {
    throw new Error("review.js contains a closing script tag; inline build is unsafe");
  }
  const data = escapeForInlineScript(JSON.stringify(payload));
  const inline = [
    `<script>window.__GLYPHWERK_CARDS__=${data};</script>`,
    "<script type=\"module\">",
    source,
    "</script>",
  ].join("\n");
  return html.replace(SCRIPT_TAG, inline);
}

function main(argv) {
  const demo = argv[0] === "--demo";
  const input = demo ? resolve(HERE, "demo-cards.json") : argv[0];
  const output = argv[1];
  if (!input || !output) {    console.error("usage: node build-standalone.mjs <cards.json> <out.html>");
    console.error("       node build-standalone.mjs --demo <out.html>");
    process.exit(2);
  }
  const payload = JSON.parse(readFileSync(input, "utf8"));
  if (demo) payload.demo = true;
  const cards = readCards(payload);
  const html = buildStandalone({
    html: readFileSync(resolve(HERE, "index.html"), "utf8"),
    source: readFileSync(resolve(HERE, "review.js"), "utf8"),
    payload,
  });
  writeFileSync(output, html);
  console.log(`${cards.cards.length} cards, ${cards.entries} entries -> ${output}`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2));
}
