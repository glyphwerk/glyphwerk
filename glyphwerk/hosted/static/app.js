// Glyphwerk Workshop (prototype): login state, "join first", hack and language picker.
// Every value from the server goes in as text, never as markup.
"use strict";

const BASE = document.querySelector('meta[name="glyphwerk-base"]').content;
const STRINGS = {
  de: {
    workshop: "Werkstatt", logout: "Abmelden", loading: "Lädt …",
    welcome_title: "Übersetzen und prüfen für alle Glyphwerk-ROM-Hacks",
    welcome_text: "Melde dich mit Discord an. Die Werkstatt ist für Mitglieder des Glyphwerk-Discords.",
    login: "Mit Discord anmelden", login_off: "Die Anmeldung ist auf diesem Server noch nicht eingerichtet.",
    join_title: "Erst dem Glyphwerk-Discord beitreten",
    join_text: "Du bist angemeldet, aber dieses Konto ist noch nicht im Glyphwerk-Discord. Tritt dem Server bei und melde dich dann neu an.",
    join_button: "Discord beitreten", relogin: "Neu anmelden",
    pick_title: "ROM-Hack und Sprache wählen", texts: "Texte", reviewed: "Von Menschen geprüft",
    ai: "KI-Entwürfe", footer: "Prototyp. Karten, Vorschläge und Abstimmung folgen.",
    atlas_missing: "Für diese Sprache gibt es noch keinen Atlas auf dem Server.",
    atlas_unreadable: "Der Atlas dieser Sprache ist nicht lesbar.",
    atlas_ok: "Nur Lesen: Karten, Vorschläge und Abstimmung kommen als Nächstes.",
    error: "Etwas ist schiefgelaufen:", logged_in_as: "Angemeldet als",
  },
  en: {
    workshop: "Workshop", logout: "Log out", loading: "Loading…",
    welcome_title: "Translate and review every Glyphwerk ROM hack",
    welcome_text: "Log in with Discord. The workshop is open to members of the Glyphwerk Discord.",
    login: "Log in with Discord", login_off: "Login is not set up on this server yet.",
    join_title: "Join the Glyphwerk Discord first",
    join_text: "You are logged in, but this account is not a member of the Glyphwerk Discord yet. Join the server, then log in again.",
    join_button: "Join the Discord", relogin: "Log in again",
    pick_title: "Pick a ROM hack and a language", texts: "Texts", reviewed: "Reviewed by people",
    ai: "AI drafts", footer: "Prototype. Cards, suggestions and votes follow.",
    atlas_missing: "There is no atlas for this language on the server yet.",
    atlas_unreadable: "The atlas for this language cannot be read.",
    atlas_ok: "Read only: cards, suggestions and votes come next.",
    error: "Something went wrong:", logged_in_as: "Logged in as",
  },
};
const LANG = (navigator.language || "en").toLowerCase().startsWith("de") ? "de" : "en";
const T = STRINGS[LANG];
const $ = (id) => document.getElementById(id);
let csrf = "";

function show(id) {
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== id;
}

function fail(message) {
  $("error-text").textContent = `${T.error} ${message}`;
  show("error");
}

async function getJson(path) {
  const response = await fetch(BASE + path, { credentials: "same-origin" });
  const data = await response.json().catch(() => ({}));
  return { status: response.status, data };
}

function number(value) {
  return typeof value === "number" ? value.toLocaleString(LANG) : "–";
}

async function openStatus(hack, code) {
  const { status, data } = await getJson(`/api/p/${encodeURIComponent(hack)}/${encodeURIComponent(code)}/status`);
  if (status !== 200) return fail(data.error || String(status));
  $("status-title").textContent = `${data.name} · ${data.language}`;
  $("f-texts").textContent = number(data.texts);
  $("f-reviewed").textContent = number(data.reviewed);
  $("f-ai").textContent = number(data.ai_marked);
  $("status-note").textContent = T["atlas_" + data.atlas] || "";
  $("status").hidden = false;
  for (const chip of document.querySelectorAll(".lang")) {
    chip.setAttribute("aria-pressed", String(chip.dataset.hack === hack && chip.dataset.code === code));
  }
  history.replaceState(null, "", `#p/${hack}/${code}`);
}

function renderHacks(hacks) {
  const box = $("hacks");
  box.replaceChildren();
  for (const hack of hacks) {
    const card = document.createElement("article");
    card.className = "hack";
    const title = document.createElement("h2");
    title.textContent = hack.name;
    const base = document.createElement("p");
    base.className = "note";
    base.textContent = hack.base_game || "";
    const row = document.createElement("div");
    row.className = "row";
    for (const lang of hack.languages) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "lang";
      chip.dataset.hack = hack.id;
      chip.dataset.code = lang.code;
      chip.setAttribute("aria-pressed", "false");
      const share = lang.atlas === "ok" && lang.texts ? Math.round((100 * lang.reviewed) / lang.texts) : null;
      chip.textContent = share === null ? lang.code : `${lang.code} · ${share} %`;
      chip.addEventListener("click", () => openStatus(hack.id, lang.code));
      row.append(chip);
    }
    card.append(title, base, row);
    box.append(card);
  }
}

async function start() {
  for (const node of document.querySelectorAll("[data-t]")) {
    if (T[node.dataset.t]) node.textContent = T[node.dataset.t];
  }
  document.documentElement.lang = LANG;
  const health = await getJson("/healthz");
  const me = await getJson("/api/me");
  if (me.status !== 200) return fail(String(me.status));
  const login = BASE + "/auth/discord/start";
  $("login").href = login;
  $("relogin").href = login;
  if (!me.data.logged_in) {
    $("login-off").hidden = Boolean(health.data.login_configured);
    $("login").hidden = !health.data.login_configured;
    return show("welcome");
  }
  csrf = me.data.csrf;
  $("who").textContent = `${T.logged_in_as} ${me.data.name}`;
  $("who").hidden = false;
  $("logout").hidden = false;
  if (!me.data.member) {
    $("invite").href = me.data.invite;
    return show("join");
  }
  const hacks = await getJson("/api/hacks");
  if (hacks.status !== 200) return fail(hacks.data.error || String(hacks.status));
  renderHacks(hacks.data.hacks);
  show("pick");
  const wanted = /^#p\/([a-z0-9][a-z0-9-]{0,39})\/([a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?)$/.exec(location.hash);
  if (wanted) openStatus(wanted[1], wanted[2]);
}

$("logout").addEventListener("click", async () => {
  const response = await fetch(BASE + "/auth/logout", {
    method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": csrf },
  });
  if (response.ok) location.replace(BASE + "/");
  else fail(String(response.status));
});

start().catch((error) => fail(String(error)));
