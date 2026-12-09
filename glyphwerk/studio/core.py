"""Studio v0: a local workshop on top of one atlas (docs/STUDIO.md).

The atlas stays the only store of texts. The studio adds an edit log in a sidecar file next to it
(``x.db`` -> ``x.studio.db``), attached to the same SQLite connection so that every edit changes both files in
one transaction:

- every save records the target it was made against (``base_target``), who made it, and whether the
  text it replaced was an AI draft; a save against a stale base becomes an open suggestion instead;
- incoming exchange packages never change a text directly, they land in the owner's inbox;
- the owner marks which texts may leave the machine (``share``); only those are exported.

Nothing here reads or stores ROM bytes, except ``export_operations``, which reads the base ROM the
caller passes in to build and diff it, and stores only hashes and the resulting operation file.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path

from glyphwerk import atlas
from glyphwerk.atlas.core import REQUIRED_CONTEXT, SPOKEN_EXCLUDED, now
from glyphwerk.codec.width import FontWidths
from glyphwerk.glossary import TermBase
from glyphwerk.l10n import check_entry
from glyphwerk.profile import GameProfile
from glyphwerk.review import StyleRules, _clean_target, style_findings

SIDECAR_VERSION = "1"
EXCHANGE_FORMAT = "glyphwerk-exchange"
EXCHANGE_VERSION = 1
VIEWS = ("all", "todo", "ai", "errors", "edited", "shared", "inbox")
_ID = re.compile(r"[A-Za-z0-9_.:/-]{1,200}")

SIDECAR_SQL = """
CREATE TABLE IF NOT EXISTS studio.meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS studio.edit (
  id            INTEGER PRIMARY KEY,
  text_id       INTEGER NOT NULL,
  action        TEXT NOT NULL CHECK (action IN ('edit', 'approve', 'suggest', 'accept', 'reject')),
  state         TEXT NOT NULL CHECK (state IN ('applied', 'open', 'accepted', 'rejected')),
  origin        TEXT NOT NULL CHECK (origin IN ('studio', 'exchange')),
  author        TEXT NOT NULL,
  machine       INTEGER NOT NULL DEFAULT 0 CHECK (machine IN (0, 1)),
  base_target   TEXT,
  base_machine  INTEGER,
  target        TEXT,
  source_sha256 TEXT NOT NULL,
  suggestion_id INTEGER,
  package       TEXT,
  created_at    TEXT NOT NULL,
  decided_by    TEXT,
  decided_at    TEXT
);
CREATE INDEX IF NOT EXISTS studio.edit_text ON edit (text_id);
CREATE TABLE IF NOT EXISTS studio.share (
  text_id     INTEGER PRIMARY KEY,
  shared_by   TEXT NOT NULL,
  shared_at   TEXT NOT NULL,
  exported_at TEXT
);
"""


class StudioError(ValueError):
    """A studio action that cannot be done as asked (conflict, bad input, failed gate)."""


def text_hash(value: str | None) -> str:
    """SHA-256 of a text in Glyphwerk notation (UTF-8); the empty string for "no target"."""
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def sidecar_path(atlas_path: str | Path) -> Path:
    """``x.db`` -> ``x.studio.db``: the same suffix as the atlas, so an ignore rule for the atlas (it holds game
    text and is private) covers the edit log too."""
    path = Path(atlas_path)
    return path.with_name(f"{path.stem}.studio{path.suffix}" if path.suffix else f"{path.name}.studio")


class Studio:
    """One atlas, one ROM of it, one local user. Every write is one transaction over atlas and sidecar."""

    def __init__(self, atlas_path: str | Path, *, rom: str, user: str, project: str | None = None,
                 profile: GameProfile | None = None, fonts: FontWidths | None = None,
                 glossary: list[dict] | None = None, style: StyleRules | None = None,
                 default_window: str | None = None):
        if not isinstance(user, str) or not user.strip() or "@" in user:
            raise StudioError("user must be a handle (not empty, not an e-mail address)")
        self.path = Path(atlas_path)
        self.conn = atlas.connect(self.path)
        self.conn.execute("ATTACH DATABASE ? AS studio", (str(sidecar_path(self.path)),))
        self.conn.executescript(SIDECAR_SQL)
        version = self.conn.execute("SELECT value FROM studio.meta WHERE key = 'sidecar_version'").fetchone()
        if version is None:
            self.conn.execute("INSERT INTO studio.meta (key, value) VALUES ('sidecar_version', ?)", (SIDECAR_VERSION,))
            self.conn.commit()
        elif version[0] != SIDECAR_VERSION:
            raise StudioError(f"studio sidecar version {version[0]}, this Glyphwerk reads {SIDECAR_VERSION}")
        self.project = atlas.project_id(self.conn, project)
        self.rom_id = atlas.rom_id(self.conn, self.project, rom)
        row = self.conn.execute("SELECT label, sha256 FROM rom WHERE id = ?", (self.rom_id,)).fetchone()
        self.rom_label, self.rom_sha256 = row["label"], row["sha256"]
        self.user = user.strip()
        self.profile = profile
        base = fonts or FontWidths.load()
        self.fonts = FontWidths(base.width_by_byte, profile.buffer_max_px) if profile else base
        self.termbase = TermBase(glossary) if glossary else None
        self.style = style or StyleRules()
        if default_window and (profile is None or default_window not in profile.windows):
            raise StudioError(f"default window {default_window!r} needs a profile that defines it")
        self.default_window = default_window
        self._site_map: dict[int, list[int]] | None = None

    def close(self) -> None:
        self.conn.close()

    # --- reading ---------------------------------------------------------------------------------------------

    def _text(self, text_id: int) -> sqlite3.Row:
        if type(text_id) is not int:
            raise StudioError(f"text id must be an integer: {text_id!r}")
        row = self.conn.execute("SELECT * FROM text WHERE id = ? AND rom_id = ?", (text_id, self.rom_id)).fetchone()
        if row is None:
            raise StudioError(f"no text {text_id} in ROM {self.rom_label!r}")
        return row

    def _sites(self, address: int) -> list[int]:
        """Text pointer sites per target, loaded once per ROM (one query instead of one per text; the studio
        never changes pointers)."""
        if self._site_map is None:
            self._site_map = {}
            for target, site in self.conn.execute(
                    "SELECT target, site FROM pointer WHERE rom_id = ? AND class = 'text'", (self.rom_id,)):
                self._site_map.setdefault(target, []).append(site)
            for sites in self._site_map.values():
                sites.sort()
        return self._site_map.get(address, [])

    def entry(self, row: Mapping, target: str | None = None) -> dict:
        """The text as a catalog entry, so the catalog checks apply unchanged."""
        window = row["window_name"] or self.default_window
        entry = {"id": row["key"] if row["key"] and _ID.fullmatch(row["key"]) else f"t.{row['address']:x}",
                 "source": row["source"], "target": (row["target"] or "") if target is None else target,
                 "category": row["category"]}
        if row["max_bytes"]:
            entry["max_bytes"] = row["max_bytes"]
            if self._sites(row["address"]):
                entry["placement"] = "relocate"  # a grown text moves to free space, l10n build does that
        if window and self.profile is not None:
            entry["window"] = window
        return entry

    def findings(self, row: Mapping, target: str | None = None) -> list[dict]:
        entry = self.entry(row, target)
        found = check_entry(entry, self.profile, self.fonts, self.termbase)  # type: ignore[arg-type]
        found += style_findings(entry["id"], entry["target"], self.style)
        out = [f.as_dict() for f in found]
        if missing := self.missing_context(row["id"]):
            out.append({"id": entry["id"], "code": "context", "severity": "warning",
                        "message": f"Spoken line: {', '.join(missing)} missing; needed before review (atlas rule 7)"})
        return out

    def missing_context(self, text_id: int) -> list[str]:
        """Atlas rule 7 for one text: a spoken line (a context row that is not a sign or menu) needs speaker,
        speaker gender and tone. The fields count per text, so one complete row is enough."""
        rows = self.conn.execute(
            "SELECT event, speaker, speaker_gender, tone FROM context WHERE text_id = ?", (text_id,)).fetchall()
        if not any((r["event"] or "") not in SPOKEN_EXCLUDED for r in rows):
            return []
        return [name for name in REQUIRED_CONTEXT if not any(r[name] for r in rows)]

    def _context(self, ids: list[int]) -> dict[int, list[dict]]:
        out: dict[int, list[dict]] = {}
        if not ids:
            return out
        marks = ",".join("?" * len(ids))
        for r in self.conn.execute(
                f"SELECT c.text_id, c.place, c.event, c.speaker, c.note, m.name AS map_name, m.map_key "
                f"FROM context c LEFT JOIN map m ON m.id = c.map_id WHERE c.text_id IN ({marks}) ORDER BY c.id", ids):
            out.setdefault(r["text_id"], []).append({k: r[k] for k in r.keys() if k != "text_id" and r[k] is not None})
        return out

    def card(self, row: sqlite3.Row, context: list[dict] | None = None, *, history: bool = False) -> dict:
        shared = self.conn.execute("SELECT 1 FROM studio.share WHERE text_id = ?", (row["id"],)).fetchone()
        card = {"id": row["id"], "key": row["key"], "address": f"0x{row['address']:X}", "source": row["source"],
                "target": row["target"] or "", "status": row["status"], "machine": row["machine"],
                "window": row["window_name"] or self.default_window, "category": row["category"],
                "max_bytes": row["max_bytes"], "shared": bool(shared),
                "context": context if context is not None else self._context([row["id"]]).get(row["id"], []),
                "findings": self.findings(row)}
        if history:
            card["history"] = [dict(r) for r in self.conn.execute(
                "SELECT id, action, state, origin, author, machine, base_target, target, created_at, decided_by, "
                "decided_at FROM studio.edit WHERE text_id = ? ORDER BY id", (row["id"],))]
        return card

    def texts(self, *, view: str = "all", q: str | None = None, limit: int = 100, offset: int = 0) -> dict:
        """One page of cards. ``view`` is one of VIEWS; ``q`` searches key, source, target and context."""
        if view not in VIEWS:
            raise StudioError(f"view must be one of {', '.join(VIEWS)}")
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        where, args = ["t.rom_id = ?"], [self.rom_id]
        if view == "todo":
            where.append("(t.target IS NULL OR t.target = '')")
        elif view == "ai":
            where.append("t.machine = 1")
        elif view == "edited":
            where.append("t.id IN (SELECT text_id FROM studio.edit WHERE origin = 'studio')")
        elif view == "shared":
            where.append("t.id IN (SELECT text_id FROM studio.share)")
        elif view == "inbox":
            where.append("t.id IN (SELECT text_id FROM studio.edit WHERE state = 'open')")
        if q:
            pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(t.key LIKE ? ESCAPE '\\' OR t.source LIKE ? ESCAPE '\\' OR t.target LIKE ? ESCAPE '\\' "
                         "OR t.id IN (SELECT text_id FROM context WHERE place LIKE ? ESCAPE '\\' "
                         "OR speaker LIKE ? ESCAPE '\\'))")
            args += [pattern] * 5
        sql = "SELECT t.* FROM text t WHERE " + " AND ".join(where) + " ORDER BY t.address"
        if view == "errors":
            rows, skipped = [], 0
            for row in self.conn.execute(sql, args):
                if any(f["severity"] == "error" for f in self.findings(row)):
                    if skipped < offset:
                        skipped += 1
                        continue
                    rows.append(row)
                    if len(rows) >= limit:
                        break
            total = None
        else:
            total = self.conn.execute("SELECT count(*) FROM (" + sql + ")", args).fetchone()[0]
            rows = self.conn.execute(sql + " LIMIT ? OFFSET ?", [*args, limit, offset]).fetchall()
        context = self._context([r["id"] for r in rows])
        return {"view": view, "total": total, "offset": offset,
                "cards": [self.card(r, context.get(r["id"], [])) for r in rows]}

    def text(self, text_id: int) -> dict:
        return self.card(self._text(text_id), history=True)

    def check(self, text_id: int, target: str) -> list[dict]:
        return self.findings(self._text(text_id), _clean_target(target))

    def stats(self) -> dict:
        r = self.conn.execute(
            "SELECT count(*) AS texts, sum(target IS NOT NULL AND target != '') AS translated, "
            "sum(status IN ('reviewed', 'final')) AS reviewed, sum(machine = 1) AS ai_marked "
            "FROM text WHERE rom_id = ?", (self.rom_id,)).fetchone()
        e = self.conn.execute(
            "SELECT count(DISTINCT CASE WHEN origin = 'studio' THEN text_id END) AS edited, "
            "sum(state = 'open') AS inbox FROM studio.edit").fetchone()
        shared = self.conn.execute("SELECT count(*), sum(exported_at IS NULL) FROM studio.share").fetchone()
        return {"project": self.project, "rom": self.rom_label, "user": self.user, **dict(r),
                "edited": e["edited"] or 0, "inbox": e["inbox"] or 0, "shared": shared[0],
                "shared_not_exported": shared[1] or 0}

    # --- writing ---------------------------------------------------------------------------------------------

    def _log(self, row: Mapping, *, action: str, state: str, target: str | None, origin: str = "studio",
             author: str | None = None, machine: int = 0, base_target: str | None = None,
             base_machine: int | None = None, suggestion_id: int | None = None, package: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO studio.edit (text_id, action, state, origin, author, machine, base_target, base_machine, "
            "target, source_sha256, suggestion_id, package, created_at, decided_by, decided_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (row["id"], action, state, origin, author or self.user, machine, base_target, base_machine, target,
             text_hash(row["source"]), suggestion_id, package, now(),
             self.user if state in ("applied", "accepted", "rejected") else None,
             now() if state in ("applied", "accepted", "rejected") else None))
        return cur.lastrowid

    def _apply(self, row: sqlite3.Row, target: str, *, author: str, machine: int) -> int:
        """Write a new target: one accepted suggestion row in the atlas, target and status on the text.

        A human edit of a reviewed or final text takes it back to ``translated``: the review was for the old
        wording. An AI target keeps the AI mark until a human approves it."""
        stamp = now()
        cur = self.conn.execute(
            "INSERT INTO suggestion (text_id, target, author, machine, state, created_at, decided_by, decided_at) "
            "VALUES (?, ?, ?, ?, 'accepted', ?, ?, ?)", (row["id"], target, author, machine, stamp, self.user, stamp))
        status = "translated" if target else "untranslated"
        self.conn.execute("UPDATE text SET target = ?, status = ?, machine = ? WHERE id = ?",
                          (target or None, status, machine, row["id"]))
        self.conn.execute("UPDATE studio.share SET exported_at = NULL WHERE text_id = ?", (row["id"],))
        return cur.lastrowid

    def save(self, text_id: int, target: str, *, base: str | None, machine: bool = False) -> dict:
        """Save a target written against ``base`` (the target the editor was showing).

        If the text changed since then, nothing is overwritten: the edit becomes an open suggestion and the
        result says ``conflict``."""
        target = _clean_target(target)
        with self.conn:
            row = self._text(text_id)
            current = row["target"] or ""
            base = "" if base is None else _clean_target(base)
            if target == current:
                return {"saved": False, "card": self.card(row, history=True)}
            if base != current:
                self._log(row, action="suggest", state="open", target=target, machine=int(machine),
                          base_target=base, base_machine=None)
                return {"saved": False, "conflict": True, "card": self.card(self._text(text_id), history=True)}
            suggestion = self._apply(row, target, author=self.user, machine=int(machine))
            self._log(row, action="edit", state="applied", target=target, machine=int(machine),
                      base_target=current, base_machine=row["machine"], suggestion_id=suggestion)
        return {"saved": True, "card": self.card(self._text(text_id), history=True)}

    def approve(self, text_id: int) -> dict:
        """A human review: status ``reviewed`` and the AI mark cleared. Refused while a check reports an error."""
        with self.conn:
            row = self._text(text_id)
            if not row["target"]:
                raise StudioError(f"text {text_id} has no target to approve")
            errors = [f for f in self.findings(row) if f["severity"] == "error"]
            if errors:
                raise StudioError(f"text {text_id}: fix {len(errors)} check error(s) before approving")
            if missing := self.missing_context(text_id):
                raise StudioError(f"text {text_id}: spoken line without {', '.join(missing)} (atlas rule 7)")
            if row["status"] != "final":
                self.conn.execute("UPDATE text SET status = 'reviewed', machine = 0 WHERE id = ?", (text_id,))
            self._log(row, action="approve", state="applied", target=row["target"], base_target=row["target"],
                      base_machine=row["machine"])
        return self.text(text_id)

    def share(self, text_ids: Iterable[int], *, shared: bool = True) -> int:
        """The owner's decision which texts may leave this machine (exchange export). Returns rows changed."""
        changed = 0
        with self.conn:
            for text_id in text_ids:
                row = self._text(text_id)
                if shared:
                    if not row["target"]:
                        raise StudioError(f"text {text_id} has no target to share")
                    cur = self.conn.execute(
                        "INSERT OR IGNORE INTO studio.share (text_id, shared_by, shared_at) VALUES (?, ?, ?)",
                        (text_id, self.user, now()))
                else:
                    cur = self.conn.execute("DELETE FROM studio.share WHERE text_id = ?", (text_id,))
                changed += cur.rowcount
        return changed

    def inbox(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT e.*, t.source, t.target AS current, t.address FROM studio.edit e JOIN text t ON t.id = e.text_id "
            "WHERE e.state = 'open' ORDER BY e.id").fetchall()
        return [{"edit": r["id"], "text_id": r["text_id"], "address": f"0x{r['address']:X}", "author": r["author"],
                 "origin": r["origin"], "machine": r["machine"], "source": r["source"], "current": r["current"] or "",
                 "proposed": r["target"], "base_target": r["base_target"], "package": r["package"],
                 "stale": (r["base_target"] or "") != (r["current"] or ""), "created_at": r["created_at"]}
                for r in rows]

    def decide(self, edit_id: int, *, accept: bool) -> dict:
        """The owner takes over an open suggestion (``accept``) or rejects it. Accepting applies its target."""
        if type(edit_id) is not int:
            raise StudioError(f"edit id must be an integer: {edit_id!r}")
        with self.conn:
            edit = self.conn.execute("SELECT * FROM studio.edit WHERE id = ? AND state = 'open'", (edit_id,)).fetchone()
            if edit is None:
                raise StudioError(f"no open suggestion {edit_id}")
            row = self._text(edit["text_id"])
            if edit["source_sha256"] != text_hash(row["source"]):
                raise StudioError(f"suggestion {edit_id} was made for another source text")
            state = "accepted" if accept else "rejected"
            suggestion = None
            if accept:
                suggestion = self._apply(row, edit["target"], author=edit["author"], machine=edit["machine"])
            self.conn.execute(
                "UPDATE studio.edit SET state = ?, decided_by = ?, decided_at = ?, suggestion_id = ? WHERE id = ?",
                (state, self.user, now(), suggestion, edit_id))
            self._log(row, action="accept" if accept else "reject", state="applied", target=edit["target"],
                      base_target=row["target"] or "", base_machine=row["machine"], suggestion_id=suggestion)
        return self.text(edit["text_id"])

    # --- exchange (online workshop <-> studio) ---------------------------------------------------------------

    def export_exchange(self, *, author: str | None = None, mark: bool = True) -> dict:
        """The owner's shared texts as a ``glyphwerk-exchange`` v1 package (format agreed with the online
        workshop). ``base`` carries the hashes of the source and of the target the first unexported edit
        was made against, so the receiver can tell a clean update from a conflict.

        Callers that write the package to a file pass ``mark=False`` and call ``mark_exported`` only after
        the file exists, so a failed write does not count as an export."""
        rows = []
        shared = self.conn.execute(
            "SELECT t.*, s.exported_at FROM studio.share s JOIN text t ON t.id = s.text_id "
            "WHERE t.rom_id = ? ORDER BY t.address", (self.rom_id,)).fetchall()
        for row in shared:
            first = self.conn.execute(
                "SELECT base_target FROM studio.edit WHERE text_id = ? AND state = 'applied' "
                "AND action IN ('edit', 'accept') AND (? IS NULL OR created_at > ?) ORDER BY id LIMIT 1",
                (row["id"], row["exported_at"], row["exported_at"])).fetchone()
            base_target = first["base_target"] if first else row["target"]
            rows.append({"table": "text", "rom": self.rom_label, "address": f"0x{row['address']:X}",
                         "target": row["target"] or "", "status": row["status"], "machine": row["machine"],
                         "base": {"source_sha256": text_hash(row["source"]), "target_sha256": text_hash(base_target)}})
        package = {"format": EXCHANGE_FORMAT, "version": EXCHANGE_VERSION, "project": self.project,
                   "rom": {"label": self.rom_label, "sha256": self.rom_sha256}, "created_at": now(),
                   "author": author or self.user, "rows": rows, "operations": []}
        if mark:
            self.mark_exported(package)
        return package

    def mark_exported(self, package: Mapping) -> int:
        """Record that ``package`` left the machine: its rows count as exported at its ``created_at``."""
        addresses = [atlas.to_offset(row["address"]) for row in package.get("rows", []) if row.get("table") == "text"]
        if not addresses:
            return 0
        with self.conn:
            cur = self.conn.execute(
                f"UPDATE studio.share SET exported_at = ? WHERE text_id IN (SELECT id FROM text WHERE rom_id = ? "
                f"AND address IN ({','.join('?' * len(addresses))}))",
                (package["created_at"], self.rom_id, *addresses))
        return cur.rowcount

    def import_exchange(self, package: Mapping, *, name: str = "package") -> dict:
        """Rows of a package become open suggestions in the owner's inbox; nothing is applied directly.

        Rows for another project or ROM, ``text`` rows without ``base.source_sha256`` and rows whose source
        hash differs are rejected and counted. ``machine`` is the sender's claim and is kept as given."""
        if package.get("format") != EXCHANGE_FORMAT or package.get("version") != EXCHANGE_VERSION:
            raise StudioError(f"{name}: not a {EXCHANGE_FORMAT} v{EXCHANGE_VERSION} package")
        if package.get("project") != self.project:
            raise StudioError(f"{name}: package is for project {package.get('project')!r}, not {self.project!r}")
        rom = package.get("rom") or {}
        if rom.get("sha256") and rom["sha256"] != self.rom_sha256:
            raise StudioError(f"{name}: package is for another ROM ({rom.get('label')!r})")
        counts = {"inbox": 0, "unchanged": 0, "rejected_source": 0, "no_base": 0, "unknown_text": 0, "ignored": 0}
        author = str(package.get("author") or "exchange")
        with self.conn:
            for item in package.get("rows", []):
                table = item.get("table")
                if table not in ("text", "suggestion"):
                    counts["ignored"] += 1
                    continue
                address = atlas.to_offset(item.get("address") if table == "text" else item.get("text_address"))
                row = self.conn.execute("SELECT * FROM text WHERE rom_id = ? AND address = ?",
                                        (self.rom_id, address)).fetchone()
                if row is None:
                    counts["unknown_text"] += 1
                    continue
                target = item.get("target")
                if not isinstance(target, str):
                    raise StudioError(f"{name}: row for 0x{address:X} has no target")
                target = _clean_target(target)
                base = item.get("base") or {}
                if table == "text" and not base.get("source_sha256"):
                    # Without the source hash nothing proves the row translates today's source text.
                    counts["no_base"] += 1
                    continue
                if base.get("source_sha256") and base["source_sha256"] != text_hash(row["source"]):
                    counts["rejected_source"] += 1
                    continue
                if target == (row["target"] or ""):
                    counts["unchanged"] += 1
                    continue
                clean_base = base.get("target_sha256") in (None, text_hash(row["target"]))
                base_target = (row["target"] or "") if clean_base else None
                self._log(row, action="suggest", state="open", target=target, origin="exchange",
                          author=str(item.get("author") or author), machine=int(bool(item.get("machine"))),
                          base_target=base_target, package=name)
                counts["inbox"] += 1
        return counts

    # --- catalog, manifest and operations --------------------------------------------------------------------

    def selection(self, scope: str) -> list[sqlite3.Row]:
        """Texts for a build: ``edited`` (changed in this studio), ``shared`` or ``translated`` (every target)."""
        sql = {"edited": "SELECT * FROM text WHERE rom_id = ? AND target IS NOT NULL AND target != '' AND id IN "
                         "(SELECT text_id FROM studio.edit WHERE state = 'applied' AND action IN ('edit', 'accept'))",
               "shared": "SELECT * FROM text WHERE rom_id = ? AND target IS NOT NULL AND target != '' AND id IN "
                         "(SELECT text_id FROM studio.share)",
               "translated": "SELECT * FROM text WHERE rom_id = ? AND target IS NOT NULL AND target != ''"}.get(scope)
        if sql is None:
            raise StudioError("scope must be edited, shared or translated")
        return self.conn.execute(sql + " ORDER BY address", (self.rom_id,)).fetchall()

    def export_catalog(self, scope: str = "edited") -> tuple[dict, dict]:
        """A schema-1 catalog and an extract-style manifest for ``glyphwerk l10n build``, from the atlas."""
        entries, manifest_entries = [], []
        for row in self.selection(scope):
            entry = self.entry(row)
            sites = self._sites(row["address"])
            entries.append(entry)
            manifest_entries.append({"id": entry["id"], "offset": row["address"], "byte_length": row["byte_length"],
                                     "inplace_budget": row["max_bytes"],
                                     "sites": [{"offset": s, "kind": "aligned", "aligned": s % 4 == 0} for s in sites]})
        project = self.conn.execute("SELECT source_language, target_language FROM project WHERE id = ?",
                                    (self.project,)).fetchone()
        catalog = {"schema_version": 1, "source_language": project["source_language"],
                   "language": project["target_language"], "entries": entries}
        manifest = {"schema_version": 1, "tool": "glyphwerk studio", "rom_sha256": self.rom_sha256,
                    "entries": manifest_entries}
        return catalog, manifest

    def export_operations(self, rom: bytes, *, scope: str = "edited", name: str = "studio_ops.json",
                          record: bool = True) -> dict:
        """Build the selected texts into ``rom`` with ``l10n build`` and its gates, and return the change as a
        SHA-pinned operation file. Refused when the ROM is not this atlas ROM or the build reports a problem.
        The file is checked by applying it again; with ``record`` it is imported into the atlas."""
        from glyphwerk.l10n_build import build_rom
        from glyphwerk.rom.operations import apply_operations, operations_from_diff

        if hashlib.sha256(rom).hexdigest() != self.rom_sha256:
            raise StudioError(f"this ROM is not {self.rom_label!r} (sha256 differs)")
        catalog, manifest = self.export_catalog(scope)
        if not catalog["entries"]:
            raise StudioError(f"nothing to build: no {scope} texts with a target")
        result = build_rom(rom, catalog, manifest)
        if result.problems:
            raise StudioError(f"l10n build reports {len(result.problems)} problem(s), first: {result.problems[0]}")
        spec = operations_from_diff(rom, result.rom)
        patched, _ops = apply_operations(rom, spec)
        if patched != result.rom:
            raise StudioError("operation file does not reproduce the build")
        report = {"name": name, "entries": len(catalog["entries"]), "operations": len(spec["ops"]),
                  "input_sha256": spec["input_sha256"], "output_sha256": spec["output_sha256"],
                  "counts": result.report.get("counts", {})}
        if record:
            raw = json.dumps(spec, indent=2).encode("utf-8")
            atlas.import_operations(self.conn, self.project, raw, name=name)
        return {"operations": spec, "report": report}

    # --- style learning ----------------------------------------------------------------------------------------

    def style_pairs(self) -> list[dict]:
        """Human corrections of AI drafts: (source, AI draft, human target, author). Local input for a style
        learner; the pairs contain game text and stay private like the atlas."""
        rows = self.conn.execute(
            "SELECT e.author, e.base_target, e.target, e.created_at, t.source, t.key FROM studio.edit e "
            "JOIN text t ON t.id = e.text_id WHERE e.action IN ('edit', 'accept') AND e.state = 'applied' "
            "AND e.base_machine = 1 AND e.machine = 0 AND e.base_target != '' ORDER BY e.id").fetchall()
        return [{"key": r["key"], "source": r["source"], "draft": r["base_target"], "final": r["target"],
                 "author": r["author"], "at": r["created_at"]} for r in rows]


def import_rom_texts(atlas_path: str | Path, rom: bytes, *, label: str, role: str = "base",
                     parent: str | None = None, project: str | None = None, name: str | None = None,
                     target_language: str | None = None, source_language: str = "en",
                     profile: str | None = None, source_name: str | None = None, **extract_options) -> dict:
    """The studio's automatic import: create the atlas if needed, register the ROM by hash, extract its
    texts and pointer sites and import them. Running it again on the same ROM only updates.

    Works the same for a hack that is not public yet: nothing leaves the machine."""
    from glyphwerk.extract import extract_rom

    path = Path(atlas_path)
    created = not path.exists()
    if created:
        if not project or not target_language:
            raise StudioError("a new atlas needs --project and --target-language")
        conn = atlas.init(path, project=project, name=name or project, target_language=target_language,
                          source_language=source_language, profile=profile)
    else:
        conn = atlas.connect(path)
    try:
        pid = atlas.project_id(conn, None if created else project)
        rom_id = atlas.import_rom(conn, pid, rom, label=label, role=role, parent=parent, source_name=source_name)
        langs = conn.execute("SELECT source_language, target_language FROM project WHERE id = ?", (pid,)).fetchone()
        extraction = extract_rom(rom, language=langs["target_language"], source_language=langs["source_language"],
                                 **extract_options)
        counts = atlas.import_catalog(conn, pid, label, extraction.catalog, extraction.manifest, origin="catalog")
        return {"atlas": str(path), "created": created, "project": pid, "rom_id": rom_id, "label": label,
                "extract": {k: v for k, v in extraction.summary().items() if k != "ok"}, "import": counts}
    finally:
        conn.close()


def load_package(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
