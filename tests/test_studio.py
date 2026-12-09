"""Synthetic tests for glyphwerk.studio (no game data, no copyrighted bytes)."""
from __future__ import annotations

import http.client
import json
import queue
import shutil
import threading
from http.server import HTTPServer

import pytest

from glyphwerk import atlas
from glyphwerk.demo_data import build_synthetic_rom
from glyphwerk.rom.operations import apply_operations, operations_from_diff
from glyphwerk.studio import Studio, StudioError, sidecar_path, text_hash
from glyphwerk.studio.core import import_rom_texts
from glyphwerk.studio.server import Exports, make_handler

ROM = b"\x00" * 0x400  # stands in for a ROM where only its hash matters


def make_atlas(tmp_path, texts=(("hello", 0x200, "Hello!", None), ("bye", 0x220, "Bye!", "Tschüss!"))):
    path = tmp_path / "p.atlas"
    conn = atlas.init(path, project="demo-de", name="Demo", target_language="de")
    atlas.import_rom(conn, "demo-de", ROM, label="EN 1.0", role="base")
    rows = [json.dumps({"table": "text", "rom": "EN 1.0", "address": hex(address), "key": key, "source": source,
                        "target": target, "max_bytes": 32}) for key, address, source, target in texts]
    atlas.import_jsonl(conn, "demo-de", rows)
    conn.close()
    return path


def text_id(studio: Studio, key: str) -> int:
    return studio.conn.execute("SELECT id FROM text WHERE key = ?", (key,)).fetchone()[0]


def test_save_records_base_author_and_an_accepted_suggestion(tmp_path):
    studio = Studio(make_atlas(tmp_path), rom="EN 1.0", user="ana")
    tid = text_id(studio, "hello")

    result = studio.save(tid, "Hallo!", base="")

    assert result["saved"] and result["card"]["target"] == "Hallo!"
    edit = result["card"]["history"][-1]
    assert (edit["action"], edit["state"], edit["author"], edit["base_target"]) == ("edit", "applied", "ana", "")
    row = studio.conn.execute("SELECT author, state, target, decided_by FROM suggestion WHERE text_id = ?",
                              (tid,)).fetchone()
    assert tuple(row) == ("ana", "accepted", "Hallo!", "ana")
    assert sidecar_path(studio.path).exists()
    assert sidecar_path(tmp_path / "game.db").name == "game.studio.db"  # same suffix: same ignore rule


def test_stale_base_becomes_an_open_suggestion_and_overwrites_nothing(tmp_path):
    studio = Studio(make_atlas(tmp_path), rom="EN 1.0", user="ana")
    tid = text_id(studio, "bye")

    result = studio.save(tid, "Ciao!", base="Auf Wiedersehen!")

    assert not result["saved"] and result["conflict"]
    assert studio.text(tid)["target"] == "Tschüss!"
    inbox = studio.inbox()
    assert [(i["proposed"], i["stale"]) for i in inbox] == [("Ciao!", True)]


def test_human_edit_of_reviewed_text_goes_back_to_translated_and_approve_clears_ai(tmp_path):
    studio = Studio(make_atlas(tmp_path), rom="EN 1.0", user="ana")
    tid = text_id(studio, "bye")
    studio.save(tid, "Tschau!", base="Tschüss!", machine=True)
    assert studio.text(tid)["machine"] == 1

    studio.approve(tid)
    assert (studio.text(tid)["status"], studio.text(tid)["machine"]) == ("reviewed", 0)

    studio.save(tid, "Bis bald!", base="Tschau!")
    assert studio.text(tid)["status"] == "translated"


def test_approve_is_refused_while_a_check_reports_an_error(tmp_path):
    studio = Studio(make_atlas(tmp_path), rom="EN 1.0", user="ana")
    tid = text_id(studio, "hello")
    studio.save(tid, "Hallo, das ist viel zu lang für zweiunddreißig Bytes!", base="")

    with pytest.raises(StudioError, match="check error"):
        studio.approve(tid)


def test_approve_follows_atlas_rule_7_per_text(tmp_path):
    path = make_atlas(tmp_path)
    conn = atlas.connect(path)
    bye = conn.execute("SELECT id FROM text WHERE key = 'bye'").fetchone()[0]
    conn.execute("INSERT INTO context (text_id, event, origin) VALUES (?, 'person', 'index')", (bye,))
    conn.commit()
    conn.close()
    studio = Studio(path, rom="EN 1.0", user="ana")

    assert "context" in [f["code"] for f in studio.text(bye)["findings"]]
    with pytest.raises(StudioError, match="rule 7"):
        studio.approve(bye)

    studio.conn.execute("INSERT INTO context (text_id, event, speaker, speaker_gender, tone, origin) "
                        "VALUES (?, 'person', 'Guide', 'female', 'friendly', 'script')", (bye,))
    studio.conn.commit()
    assert studio.approve(bye)["status"] == "reviewed"  # one complete row is enough for the text


def test_only_shared_texts_leave_and_the_receiver_decides(tmp_path):
    path = make_atlas(tmp_path)
    owner = Studio(path, rom="EN 1.0", user="lead")
    hello, bye = text_id(owner, "hello"), text_id(owner, "bye")
    owner.save(hello, "Hallo!", base="")
    owner.save(bye, "Tschau!", base="Tschüss!")
    owner.share([bye])

    package = owner.export_exchange()

    assert [r["address"] for r in package["rows"]] == ["0x220"]
    row = package["rows"][0]
    assert row["base"] == {"source_sha256": text_hash("Bye!"), "target_sha256": text_hash("Tschüss!")}
    assert owner.stats()["shared_not_exported"] == 0
    owner.close()

    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other_path = other_dir / "p.atlas"
    shutil.copy(path, other_path)  # same project, another user's copy
    sidecar_path(other_path).unlink(missing_ok=True)
    conn = atlas.connect(other_path)
    conn.execute("UPDATE text SET target = 'Tschüss!' WHERE key = 'bye'")
    conn.commit()
    conn.close()
    receiver = Studio(other_path, rom="EN 1.0", user="me")

    counts = receiver.import_exchange(package, name="from-lead.json")

    assert counts["inbox"] == 1
    assert receiver.text(text_id(receiver, "bye"))["target"] == "Tschüss!"  # nothing applied by itself
    [item] = receiver.inbox()
    assert not item["stale"]
    receiver.decide(item["edit"], accept=True)
    card = receiver.text(text_id(receiver, "bye"))
    assert card["target"] == "Tschau!"
    assert card["history"][-1]["action"] == "accept"


def test_package_for_another_source_or_project_is_rejected(tmp_path):
    studio = Studio(make_atlas(tmp_path), rom="EN 1.0", user="me")
    package = {"format": "glyphwerk-exchange", "version": 1, "project": "demo-de", "rom": {"label": "EN 1.0"},
               "author": "x", "rows": [{"table": "text", "address": "0x220", "target": "Hm",
                                        "base": {"source_sha256": text_hash("Something else")}}]}
    assert studio.import_exchange(package)["rejected_source"] == 1
    assert studio.inbox() == []
    with pytest.raises(StudioError, match="project"):
        studio.import_exchange({**package, "project": "other"})


def test_text_row_without_source_hash_is_refused(tmp_path):
    studio = Studio(make_atlas(tmp_path), rom="EN 1.0", user="me")
    rows = [{"table": "text", "address": "0x220", "target": "Hm"},
            {"table": "text", "address": "0x200", "target": "Hm", "base": {"target_sha256": text_hash(None)}}]
    package = {"format": "glyphwerk-exchange", "version": 1, "project": "demo-de", "rom": {"label": "EN 1.0"},
               "author": "x", "rows": rows}
    counts = studio.import_exchange(package)
    assert counts["no_base"] == 2 and counts["inbox"] == 0
    assert studio.inbox() == []


def test_a_failed_package_write_does_not_count_as_exported(tmp_path, monkeypatch):
    from glyphwerk.studio import server

    studio = Studio(make_atlas(tmp_path), rom="EN 1.0", user="lead")
    bye = text_id(studio, "bye")
    studio.save(bye, "Tschau!", base="Tschüss!")
    studio.share([bye])

    def broken(path, data):
        raise OSError("disk full")

    monkeypatch.setattr(server, "_write_new", broken)
    with pytest.raises(OSError):
        Exports(tmp_path / "out").write(studio, "exchange")
    assert studio.stats()["shared_not_exported"] == 1
    assert studio.export_exchange(mark=False)["rows"][0]["base"]["target_sha256"] == text_hash("Tschüss!")

    monkeypatch.undo()
    Exports(tmp_path / "out").write(studio, "exchange")
    assert studio.stats()["shared_not_exported"] == 0


def test_page_json_cannot_close_the_script_block():
    from glyphwerk.studio.server import _script_json

    assert "</" not in _script_json("a</script><b>")


def test_export_operations_builds_with_gates_and_pins_the_result(tmp_path):
    synthetic = build_synthetic_rom()
    path = tmp_path / "s.atlas"
    conn = atlas.init(path, project="demo-de", name="Demo", target_language="de")
    atlas.import_rom(conn, "demo-de", synthetic.rom, label="EN 1.0", role="base")
    catalog = {"entries": [{"id": "demo.back", "source": "Go back now", "max_bytes": 12}]}
    manifest = {"entries": [{"id": "demo.back", "offset": synthetic.strcpy_str_offset, "byte_length": 12,
                             "inplace_budget": 12, "sites": [{"offset": 0x210C, "kind": "aligned"}]}]}
    atlas.import_catalog(conn, "demo-de", "EN 1.0", catalog, manifest)
    conn.close()
    studio = Studio(path, rom="EN 1.0", user="ana")
    studio.save(text_id(studio, "demo.back"), "Zurück", base="")

    with pytest.raises(StudioError, match="not 'EN 1.0'"):
        studio.export_operations(synthetic.rom + b"\x00")
    result = studio.export_operations(synthetic.rom, name="ops_test.json")

    spec = result["operations"]
    patched, ops = apply_operations(synthetic.rom, spec)
    assert len(ops) == 1 and spec["output_sha256"] != spec["input_sha256"]
    assert result["report"]["counts"]["inplace_entries"] == 1
    sets = studio.conn.execute("SELECT name, input_rom_id FROM operation_set").fetchall()
    assert [tuple(s) for s in sets] == [("ops_test.json", studio.rom_id)]


def test_operations_from_diff_merges_small_gaps_and_round_trips():
    base = bytes(range(256)) * 4
    patched = bytearray(base)
    patched[0x300:0x302] = b"\xAA\xBB"
    patched[0x304] = 0xCC  # two equal bytes in between: merged
    patched[0x320] = 0xDD  # far away: its own operation

    spec = operations_from_diff(base, bytes(patched), max_gap=2)

    assert [op["offset"] for op in spec["ops"]] == ["0x300", "0x320"]
    assert apply_operations(base, spec)[0] == bytes(patched)
    with pytest.raises(ValueError, match="same size"):
        operations_from_diff(base, base + b"\x00")


def test_style_pairs_hold_human_corrections_of_ai_drafts_only(tmp_path):
    studio = Studio(make_atlas(tmp_path), rom="EN 1.0", user="ana")
    hello, bye = text_id(studio, "hello"), text_id(studio, "bye")
    studio.save(hello, "Hallo da!", base="", machine=True)
    studio.save(hello, "Hallo!", base="Hallo da!")
    studio.save(bye, "Tschau!", base="Tschüss!")

    assert [(p["draft"], p["final"], p["author"]) for p in studio.style_pairs()] == [("Hallo da!", "Hallo!", "ana")]


def test_empty_exports_write_no_file(tmp_path):
    studio = Studio(make_atlas(tmp_path), rom="EN 1.0", user="ana")
    exports = Exports(tmp_path / "out")
    for kind, scope in (("exchange", "edited"), ("catalog", "edited")):
        with pytest.raises(StudioError, match="nothing"):
            exports.write(studio, kind, scope)
    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())
    studio.save(text_id(studio, "hello"), "Hallo!", base="")
    studio.share([text_id(studio, "hello")])
    written = exports.write(studio, "exchange")
    assert written["rows"] == 1 and json.loads(open(written["path"], encoding="utf-8").read())["rows"]


def test_user_must_be_a_handle(tmp_path):
    with pytest.raises(StudioError, match="handle"):
        Studio(make_atlas(tmp_path), rom="EN 1.0", user="someone@example.invalid")


def test_server_needs_token_and_local_host_and_saves_with_it(tmp_path):
    path = make_atlas(tmp_path)
    ready: queue.Queue = queue.Queue()

    def run() -> None:  # the studio's connection must live in the server's thread
        studio = Studio(path, rom="EN 1.0", user="ana")
        server = HTTPServer(("127.0.0.1", 0), make_handler(studio, Exports(tmp_path / "x"), "tok"))
        ready.put((server.server_port, text_id(studio, "hello")))
        for _ in range(4):
            server.handle_request()
        server.server_close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    port, tid = ready.get(timeout=10)

    def call(method, url, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request(method, url, body=json.dumps(body) if body is not None else None, headers=headers or {})
        response = conn.getresponse()
        data = json.loads(response.read())
        conn.close()
        return response.status, data

    local = {"Host": f"127.0.0.1:{port}"}
    token = {**local, "X-Glyphwerk-Token": "tok", "Content-Type": "application/json"}
    assert call("GET", "/api/stats", headers=local)[0] == 403
    assert call("GET", "/api/stats", headers={"Host": "evil.example", "X-Glyphwerk-Token": "tok"})[0] == 403
    status, data = call("POST", "/api/save", {"id": tid, "target": "Hallo!", "base": ""}, token)
    assert status == 200 and data["saved"]
    status, data = call("GET", "/api/texts?view=edited", headers=token)
    assert status == 200 and [c["target"] for c in data["cards"]] == ["Hallo!"]
    thread.join(timeout=10)


def test_import_rom_texts_creates_the_atlas_and_stores_no_rom_bytes(tmp_path):
    synthetic = build_synthetic_rom()
    path = tmp_path / "auto.atlas"

    first = import_rom_texts(path, synthetic.rom, label="EN 1.0", project="demo-de", target_language="de")
    again = import_rom_texts(path, synthetic.rom, label="EN 1.0")

    assert first["created"] and not again["created"]
    assert first["extract"]["entries"] >= 1
    conn = atlas.connect(path)
    texts = conn.execute("SELECT count(*) FROM text").fetchone()[0]
    conn.close()
    assert texts == first["extract"]["entries"]
    stored = path.read_bytes()
    for start in range(0x200, len(synthetic.rom) - 32, 0x1000):
        chunk = synthetic.rom[start:start + 32]
        if len(set(chunk)) > 4:  # skip filler; any real 32-byte run must not be in the atlas
            assert chunk not in stored
