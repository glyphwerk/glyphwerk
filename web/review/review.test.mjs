// Node self-test for web/review/review.js. Run: node web/review/review.test.mjs
// Synthetic strings only: the demo payload here is invented, not game text.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  adoptState, exportPayload, paginate, readCards, readEmbedded, romLabel, segments,
  sliceSession, tally, tallyShipped,
} from "./review.js";
import { buildStandalone, escapeForInlineScript } from "./build-standalone.mjs";

const SHA = "a".repeat(64);
const card = (id, target = "Hallo", source = "Hello") => ({ id, target, source, category: "Dialog" });

// --- segments ---------------------------------------------------------------
assert.deepEqual(segments("Hallo"), [{ kind: "text", value: "Hallo" }]);
assert.deepEqual(segments("a\\nb"), [
  { kind: "text", value: "a" },
  { kind: "esc", value: "\\n" },
  { kind: "text", value: "b" },
]);
assert.deepEqual(segments("x[#FD01]y"), [
  { kind: "text", value: "x" },
  { kind: "tag", value: "[#FD01]" },
  { kind: "text", value: "y" },
]);
// A backslash that is not an escape stays text: `\\d` is not a control code.
assert.deepEqual(segments("\\d"), [{ kind: "text", value: "\\d" }]);
// Markup in the catalog is data, never HTML: it stays inside a text run.
assert.deepEqual(segments("<b>x</b>"), [{ kind: "text", value: "<b>x</b>" }]);
// Bracket syntax that is not a four-digit hex tag stays text.
assert.deepEqual(segments("[#F]"), [{ kind: "text", value: "[#F]" }]);

// --- paginate ---------------------------------------------------------------
assert.deepEqual(paginate("eins\\nzwei"), [
  { lines: ["eins", "zwei"] },
]);
assert.deepEqual(paginate("a\\lb"), [
  { lines: ["a", "b"] },
]);
assert.deepEqual(paginate("seite1\\pseite2"), [
  { lines: ["seite1"] },
  { lines: ["seite2"] },
]);
// Empty text still has one page and one line, so the layout stays predictable.
assert.deepEqual(paginate(""), [{ lines: [""] }]);
// A colour tag does not consume a character of the line.
assert.deepEqual(paginate("[#FD01]rot"), [{ lines: ["rot"] }]);

// --- readCards --------------------------------------------------------------
const payload = { catalog_sha256: SHA, entries: 120, translated: 100,
                  cards: [card("a"), card("b")] };
const read = readCards(payload);
assert.equal(read.sha, SHA);
assert.equal(read.cards.length, 2);
assert.equal(read.entries, 120);

for (const broken of [
  null,
  {},
  { cards: [] },
  { catalog_sha256: "abc", cards: [] },
  { catalog_sha256: SHA },
  { catalog_sha256: SHA, cards: [{}] },
  { catalog_sha256: SHA, cards: [{ id: "a", target: "x" }] },
  { catalog_sha256: SHA, cards: [{ id: "", target: "x", source: "y" }] },
  { catalog_sha256: SHA, cards: [card("a"), card("a")] },
  // A ROM block must be complete: a half-rendered origin is worse than none.
  { catalog_sha256: SHA, cards: [], rom: { sha256: "xyz", size: 1 } },
  { catalog_sha256: SHA, cards: [], rom: { sha256: "a".repeat(64), size: 0 } },
  { catalog_sha256: SHA, cards: [], rom: { sha256: "a".repeat(64), size: 1.5 } },
]) {
  assert.throws(() => readCards(broken), Error);
}

// --- ROM provenance ---------------------------------------------------------
const ROM = { name: "base.gba", sha256: "a".repeat(64), size: 32 * 1024 * 1024 };
assert.deepEqual(readCards({ ...payload, rom: ROM }).rom, ROM);
assert.equal(readCards(payload).rom, null);
assert.equal(romLabel(ROM), "Quelle: base.gba · 32,0 MiB · SHA-256 aaaaaaaaaaaa…");
assert.match(romLabel(null), /^Herkunft unbekannt/);
assert.equal(romLabel({ ...ROM, name: "" }), "Quelle: ROM ohne Dateinamen · 32,0 MiB · "
  + "SHA-256 aaaaaaaaaaaa…");

// --- sliceSession -----------------------------------------------------------
const cards = Array.from({ length: 23 }, (_, index) => card(`c${index}`));
assert.deepEqual(sliceSession(cards, 0).cards.map((c) => c.id).slice(0, 2), ["c0", "c1"]);
assert.equal(sliceSession(cards, 0).cards.length, 10);
assert.equal(sliceSession(cards, 20).cards.length, 3);
assert.equal(sliceSession(cards, 20).next, 30);
// A cursor past the end yields no cards instead of throwing.
assert.equal(sliceSession(cards, 99).cards.length, 0);

// --- tally / exportPayload --------------------------------------------------
const decisions = { a: "ok", b: "fix", c: "ok" };
assert.deepEqual(tally(decisions, 120), { ok: 2, fix: 1, decided: 3, open: 117 });
// Verdicts outside ok/fix are not counted as decided; the sheet already rejects them.
assert.deepEqual(tally({ a: "maybe" }, 10), { ok: 0, fix: 0, decided: 0, open: 10 });

// --- tallyShipped -----------------------------------------------------------
// A `--limit` pack ships ten cards out of 12 780 entries; the bar must count
// the shipped cards, so a full pass ends at 10/10 and not at 10/12780.
const shipped = [card("s1"), card("s2"), card("s3")];
assert.deepEqual(tallyShipped({ s1: "ok", s2: "fix" }, shipped),
                 { ok: 1, fix: 1, decided: 2, open: 1 });
// A verdict for an id outside this shipment is ignored here but stays in the export.
assert.deepEqual(tallyShipped({ s1: "ok", gone: "ok" }, shipped),
                 { ok: 1, fix: 0, decided: 1, open: 2 });
assert.deepEqual(tallyShipped({}, []), { ok: 0, fix: 0, decided: 0, open: 0 });
// Unknown verdict strings never count as decided.
assert.deepEqual(tallyShipped({ s1: "maybe" }, shipped),
                 { ok: 0, fix: 0, decided: 0, open: 3 });

const exported = exportPayload({ sha: SHA, decisions, entries: 120,
                                reviewer: "  Test ", comments: { b: "besser" } });
assert.equal(exported.catalog_sha256, SHA);
assert.equal(exported.language, "de");
assert.deepEqual(exported.counts, { ok: 2, fix: 1 });
assert.deepEqual(exported.decisions, decisions);
assert.deepEqual(exported.comments, { b: "besser" });
assert.equal(exported.reviewer, "  Test ");
// The export must not alias the live state: a later verdict may not leak out.
exported.decisions.a = "fix";
assert.equal(decisions.a, "ok");

// --- adoptState -------------------------------------------------------------
const fresh = adoptState(null, SHA);
assert.equal(fresh.stale, false);
assert.deepEqual(fresh.state, { sha: SHA, cursor: 0, decisions: {}, comments: {}, reviewer: "" });

const resumed = adoptState({ sha: SHA, cursor: 20, decisions, comments: { b: "x" },
                             reviewer: "Anna" }, SHA);
assert.equal(resumed.stale, false);
assert.equal(resumed.state.cursor, 20);
assert.deepEqual(resumed.state.decisions, decisions);

// A rebuilt catalog invalidates verdicts but keeps the name for the credits.
const stale = adoptState({ sha: "b".repeat(64), cursor: 20, decisions, reviewer: "Anna" }, SHA);
assert.equal(stale.stale, true);
assert.deepEqual(stale.state.decisions, {});
assert.equal(stale.state.cursor, 0);
assert.equal(stale.state.reviewer, "Anna");

// --- the committed demo payload --------------------------------------------
// It is public: it must stay valid JSON (a bad escape breaks the whole page)
// and it must stay invented. Real cards are built into cards.json, never here.
const demo = readCards(JSON.parse(
  readFileSync(new URL("./demo-cards.json", import.meta.url), "utf8")));
assert.equal(demo.sha, "0".repeat(64));
assert.ok(demo.cards.length >= 1);
for (const item of demo.cards) {
  assert.ok(item.id.startsWith("demo."), `public demo card must be marked: ${item.id}`);
}

// --- standalone build -------------------------------------------------------
const ANCHOR = '<script type="module" src="review.js"></script>';
// The whole point: one file that opens from file://, so the payload must be in
// the page and must run before the module that reads it.
const embedded = readEmbedded({ ...JSON.parse(readFileSync(
  new URL("./demo-cards.json", import.meta.url), "utf8")), demo: true });
assert.equal(embedded.demo, true);
assert.equal(embedded.cards.length, demo.cards.length);

const page = buildStandalone({
  html: readFileSync(new URL("./index.html", import.meta.url), "utf8"),
  source: readFileSync(new URL("./review.js", import.meta.url), "utf8"),
  payload: { catalog_sha256: SHA, cards: [card("c0")], entries: 1 },
});
assert.ok(!page.includes('src="review.js"'), "module src must be inlined");
const dataAt = page.indexOf("__GLYPHWERK_CARDS__");
const moduleAt = page.indexOf('type="module"');
assert.ok(dataAt > 0 && moduleAt > dataAt, "payload script must come first");

// A crafted value must not be able to close the script block.
const evil = escapeForInlineScript(JSON.stringify({ t: "</script><b>x" }));
assert.ok(!evil.includes("</script") && !evil.includes("<"));
assert.throws(() => buildStandalone({ html: "<p>no tag</p>", source: "", payload: {} }),
  /no longer contains|exactly once/);

// Escape must survive a round trip and must also cover the two separators a
// JSON string may carry verbatim.
const tricky = { catalog_sha256: SHA, entries: 2, cards: [card("c0"), card("u")] };
tricky.cards[1].target = "a\u2028b\u2029c </script> <b>";
const trickyJson = JSON.stringify(tricky);
const escaped = escapeForInlineScript(trickyJson);
assert.deepEqual(JSON.parse(escaped), JSON.parse(trickyJson), "escape must not change the payload");
assert.ok(!/\u2028|\u2029/.test(escaped), "line separators must be escaped");

// The built page must carry the payload, not a fetch stub.
const builtPage = buildStandalone({
  html: readFileSync(new URL("./index.html", import.meta.url), "utf8"),
  source: readFileSync(new URL("./review.js", import.meta.url), "utf8"),
  payload: tricky,
});
const MARKER = "window.__GLYPHWERK_CARDS__=";
const payloadText = builtPage.slice(builtPage.indexOf(MARKER) + MARKER.length);
const payloadJson = payloadText.slice(0, payloadText.indexOf(";</script>"));
assert.deepEqual(JSON.parse(payloadJson), tricky, "the page must embed the exact payload");

// A page with two anchors would keep a fetching module behind the payload.
assert.throws(() => buildStandalone({
  html: `<p>${ANCHOR}${ANCHOR}</p>`, source: "", payload: {},
}), /exactly once/);

// readEmbedded must keep validating; a refactor that skipped readCards would
// let a malformed payload reach the page.
assert.throws(() => readEmbedded({ cards: "nope" }));
assert.throws(() => readEmbedded({}));

console.log("review.test.mjs: ok");
