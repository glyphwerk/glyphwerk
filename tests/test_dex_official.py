"""Tests for glyphwerk.dex_official with an invented PokeAPI snapshot (no game text, no network)."""
import csv
import json

import pytest

from glyphwerk import dex_official as dx
from glyphwerk.cli import main

WINDOW = dx.Window(230, 3)
LONG_DE = ("Dieses erfundene Wesen wandert bei jedem Vollmond über sehr hohe Bergkämme und sammelt dort "
           "leuchtende Kristalle, die es in einem verborgenen Nest tief unten im stillen Tal aufbewahrt, "
           "bis der Winter kommt und alles still wird.")
VERSIONS = [(4, 3, "gold"), (7, 5, "ruby"), (8, 5, "sapphire"), (10, 7, "firered"), (23, 15, "x")]
FLAVOR = [
    # species 1: the version of the source text fits
    (1, 7, 9, "It hums softly while it gathers\nbright pebbles."),
    (1, 7, 6, "Es summt leise, während es helle\nKiesel sammelt."),
    (1, 23, 6, "Ein anderer Text aus X."),
    # species 2: same version too long, another version fits
    (2, 7, 9, "Its tail glows when\nit dreams."),
    (2, 7, 6, LONG_DE),
    (2, 23, 6, "Sein Schweif leuchtet, wenn es träumt."),
    # species 3: nothing fits
    (3, 7, 9, "It never stops talking."),
    (3, 7, 6, LONG_DE),
    (3, 23, 6, LONG_DE + " Noch länger."),
    # species 4: gold text has a lost space; gold is never a source for de by default
    (4, 4, 9, "It rolls down\nhills for fun."),
    (4, 4, 6, "Es rollt zumSpaß Hügel hinab."),
    (4, 8, 6, "Es rollt zum Spaß Hügel hinab."),
    # species 5 and 6 share one source text
    (5, 10, 9, "A shared line of text."),
    (5, 10, 6, "Eine geteilte Zeile."),
    (6, 10, 9, "A shared line of text."),
    (6, 10, 6, "Eine andere Zeile."),
    # species 7: dash and German quotes without glyphs, soft hyphen, line-break hyphen
    (7, 10, 9, "It says hello."),
    (7, 10, 6, "Es ruft „Hallo“ – im Wald\u00ad und im Feld. Es ist sehr freund-\nlich."),
    # species 8: a glyph the font lacks
    (8, 10, 9, "It loves money."),
    (8, 10, 6, "Es liebt das €."),
]


@pytest.fixture()
def csv_dir(tmp_path):
    d = tmp_path / "csv"
    d.mkdir()
    with (d / "versions.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "version_group_id", "identifier"])
        w.writerows(VERSIONS)
    with (d / "pokemon_species_flavor_text.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["species_id", "version_id", "language_id", "flavor_text"])
        w.writerows(FLAVOR)
    return d


def catalog(*entries):
    return {"schema_version": 1, "source_language": "en", "language": "de",
            "entries": [{"id": f"dex.{i}", "source": s, "target": "", **extra} for i, (s, extra) in enumerate(entries)]}


def run(csv_dir, cat, **kw):
    src = dx.load_csv(csv_dir)
    return dx.choose(cat, src, source_language="en", target_language="de", window=WINDOW,
                     never_source=kw.pop("never_source", dx.DEFAULT_NEVER_SOURCE["de"]), **kw)


def test_same_version_first(csv_dir):
    out, rep = run(csv_dir, catalog(("It hums softly while it gathers\\nbright pebbles.", {})))
    e = out["entries"][0]
    assert e["dex_official"]["status"] == "same_version" and e["dex_official"]["version"] == "ruby"
    assert e["target"].startswith("Es summt leise")
    assert rep["counts"]["same_version"] == 1


def test_other_version_when_same_is_too_long(csv_dir):
    out, _ = run(csv_dir, catalog(("Its tail glows when it dreams.", {})))
    info = out["entries"][0]["dex_official"]
    assert info["status"] == "other_version" and info["version"] == "x"
    assert info["skipped"] == [{"version": "ruby", "result": "too_long"}]


def test_never_shortened_silently(csv_dir):
    out, rep = run(csv_dir, catalog(("It never stops talking.", {})))
    e = out["entries"][0]
    assert e["target"] == "" and e["dex_official"]["status"] == "needs_shortening"
    assert e["dex_official"]["shortest"]["version"] == "ruby"
    assert rep["counts"]["needs_shortening"] == 1


def test_gold_never_source_and_defect_pattern(csv_dir):
    out, _ = run(csv_dir, catalog(("It rolls down hills for fun.", {})))
    info = out["entries"][0]["dex_official"]
    assert info["status"] == "other_version" and info["version"] == "sapphire"
    assert info["skipped"] == []                      # gold was never a candidate
    out, _ = run(csv_dir, catalog(("It rolls down hills for fun.", {})), never_source=())
    info = out["entries"][0]["dex_official"]
    assert info["version"] == "sapphire"
    assert info["skipped"] == [{"version": "gold", "result": "defect:capital-inside-word"}]


@pytest.mark.parametrize("raw, want, fix", [
    ("nach der Ge- burt aus", "nach der Geburt aus", "line-break-hyphen"),
    ("am Ein- und Ausgang", "am Ein- und Ausgang", None),
    ("Wasser- oder Landwesen", "Wasser- oder Landwesen", None),
    ("Ein KIESELTIER rollt, KIESELTIERs Panzer", "Ein Kieseltier rollt, Kieseltiers Panzer", "caps-word"),
    ("Es hat 30 KP und ein UFO", "Es hat 30 KP und ein UFO", None),
    ("schwer wie ein LKW, PKMN-Freund", "schwer wie ein LKW, PKMN-Freund", None),
    ("Dieses POKéMON", "Dieses Pokémon", "POKéMON"),
])
def test_repair_cases(raw, want, fix):
    text, done = dx.repair(raw, "de")
    assert text == want
    assert (fix in done) if fix else done == []


@pytest.mark.parametrize("raw, want, fix", [
    ("Kristall\u00adhöhle", "Kristallhöhle", "soft-hyphen"),            # soft hyphen inside a word
    ("Wald\u00ad\nweg", "Waldweg", "line-break-hyphen"),                 # soft hyphen at an old line break
    ("30\u00a0kg und 2\u202fm", "30 kg und 2 m", "no-break-space"),
    ("Es\u200b summt\u2060 leise", "Es summt leise", "hidden-character"),  # zero-width space, word joiner
])
def test_repair_removes_invisible_characters(raw, want, fix):
    text, done = dx.repair(raw, "de")
    assert text == want and fix in done
    assert dx.hidden_characters(text) == []


def test_match_ignores_notation_codes():
    assert dx.match_key('It is called "Pebble Pal".') == dx.match_key("It is called \\qoPebble Pal\\qc.")
    assert dx.match_key("It hums\\nsoftly.") == dx.match_key("It hums softly.")
    assert dx.match_key("Hi [#FC01]{PLAYER}!") == dx.match_key("Hi !")


def test_ambiguous_unless_species_given(csv_dir):
    out, _ = run(csv_dir, catalog(("A shared line of text.", {}), ("A shared line of text.", {"species": 6})))
    assert out["entries"][0]["dex_official"] == {"status": "ambiguous", "species": [5, 6]}
    assert out["entries"][1]["target"] == "Eine andere Zeile."


def test_repairs_keep_wording(csv_dir):
    out, rep = run(csv_dir, catalog(("It says hello.", {})))
    e = out["entries"][0]
    flat = e["target"].replace("\\n", " ")
    assert "\\qoHallo\\qc - im Wald und im Feld. Es ist sehr freundlich." in flat
    assert {"„“->\\qo\\qc", "–->-", "soft-hyphen", "line-break-hyphen"} <= set(e["dex_official"]["repairs"])
    assert rep["repairs"]


def test_missing_glyph_and_no_match(csv_dir):
    out, rep = run(csv_dir, catalog(("It loves money.", {}), ("Unknown text.", {})))
    assert out["entries"][0]["dex_official"]["status"] == "missing_glyphs"
    assert out["entries"][1]["dex_official"] == {"status": "no_match"}
    assert rep["counts"]["no_match"] == 1


def test_existing_target_kept(csv_dir):
    cat = catalog(("It hums softly while it gathers bright pebbles.", {}))
    cat["entries"][0]["target"] = "Eigener Text."
    out, rep = run(csv_dir, cat)
    assert out["entries"][0]["target"] == "Eigener Text." and rep["kept_existing"] == 1


def test_check_gate(csv_dir):
    out, _ = run(csv_dir, catalog(("It hums softly while it gathers bright pebbles.", {}), ("It never stops talking.", {})))
    assert dx.check(out, WINDOW) == []
    short = out["entries"][1]
    short["target"] = "Es redet ohne Pause."
    assert [f["code"] for f in dx.check(out, WINDOW)] == ["unmarked"]
    short["shortened"] = True
    assert [f["code"] for f in dx.check(out, WINDOW)] == ["unreviewed"]
    short["reviewed_by"] = ["Lektorat"]
    assert dx.check(out, WINDOW) == []
    out["entries"][0]["target"] = LONG_DE
    assert "window" in [f["code"] for f in dx.check(out, WINDOW)]
    # an invisible character never passes the gate, even where the codec would drop or reject it
    out["entries"][0]["target"] = "Es summt\u00ad leise."
    found = dx.check(out, WINDOW)
    assert [f["code"] for f in found] == ["hidden"] and "U+00AD" in found[0]["message"]


def test_check_accepts_wrapped_targets(csv_dir):
    # a line break before a capitalised word is not a lost space
    out, _ = run(csv_dir, catalog(("It says hello.", {})))
    assert "\\n" in out["entries"][0]["target"]
    assert dx.check(out, WINDOW) == []
    assert dx.defects("Es summt\\nLeise") == [] and dx.defects("Es summtLeise") == ["capital-inside-word"]


def test_pin_refuses_other_snapshot(csv_dir):
    with pytest.raises(ValueError, match="differs from the pin"):
        dx.load_csv(csv_dir, pin={"files": {"versions.csv": "0" * 64}})


def test_online_uses_cache_and_fake_fetch(tmp_path):
    calls = []
    pages = {
        f"{dx.API}/version?limit=1000": {"results": [{"name": "ruby", "url": f"{dx.API}/version/7/"},
                                                    {"name": "x", "url": f"{dx.API}/version/23/"}]},
        f"{dx.API}/pokemon-species/1/": {"flavor_text_entries": [
            {"flavor_text": "It hums.", "language": {"name": "en"}, "version": {"name": "ruby"}},
            {"flavor_text": "Es summt.", "language": {"name": "de"}, "version": {"name": "ruby"}},
            {"flavor_text": "Il chante.", "language": {"name": "fr"}, "version": {"name": "ruby"}}]},
    }

    def fake(url):
        calls.append(url)
        return json.dumps(pages[url]).encode()

    src = dx.load_online(tmp_path / "cache", fetch=fake, delay=0, species=[1])
    assert src.texts[1] == [("ruby", "en", "It hums."), ("ruby", "de", "Es summt.")]
    assert src.provenance["fetched_now"] == 2
    again = dx.load_online(tmp_path / "cache", fetch=fake, delay=0, species=[1])
    assert again.provenance["fetched_now"] == 0 and len(calls) == 2


def test_cli_offline_and_check(csv_dir, tmp_path, capsys):
    cat = tmp_path / "cat.json"
    cat.write_text(json.dumps(catalog(("It hums softly while it gathers bright pebbles.", {}),
                                      ("It never stops talking.", {}))), encoding="utf-8")
    out, rep = tmp_path / "out.json", tmp_path / "report.md"
    assert main(["dex-official", "--catalog", str(cat), "--pokeapi-csv", str(csv_dir), "--max-px", "230",
                 "--max-lines", "3", "--out", str(out), "--report", str(rep)]) == 0
    assert "same version fits 1:1** | **1**" in rep.read_text(encoding="utf-8")
    assert json.loads(rep.with_suffix(".json").read_text(encoding="utf-8"))["counts"]["needs_shortening"] == 1
    assert main(["dex-official", "--catalog", str(out), "--max-px", "230", "--max-lines", "3", "--check"]) == 0
    with pytest.raises(SystemExit):
        main(["dex-official", "--catalog", str(cat), "--max-px", "230", "--max-lines", "3"])
