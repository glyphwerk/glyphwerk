"""Complete Fire Red Upgrade (CFRU) as a fixed engine profile for binary FireRed hacks (Pokémon Unbound and others).

Every fact below comes from the public CFRU repository, github.com/Skeli789/Complete-Fire-Red-Upgrade (master):

* ``src/save.c`` - sector data size, section sizes, the custom file signature option
* ``src/config.h`` - the flags and variables the engine reserves in its default configuration
* ``repoints`` / ``repointall`` - the code places through which the engine moves (repoints) game tables
* ``strings/`` - the engine's own text groups, which a translation has to cover besides the game's texts

and from the FireRed decompilation (github.com/pret/pokefirered): ``src/rom_header_gf.c`` (the table pointers at
0x100), ``include/save.h`` and ``include/global.h`` (vanilla save sizes). The CFRU repository has no licence file,
so nothing from it is copied here: only addresses, sizes and names, each with its source. No engine code is run.

A hack can change CFRU's defaults (another file signature, other flag numbers). Readers therefore check what they
find in the ROM or save and report "CFRU default" versus "found".
"""

from __future__ import annotations

import struct

NAME = "Complete Fire Red Upgrade (CFRU)"
SOURCE = "github.com/Skeli789/Complete-Fire-Red-Upgrade (master)"
BASE_CODE = "BPRE"  # CFRU builds on FireRed (US) 1.0 only

# ---------------------------------------------------------------- save layout (src/save.c, pokefirered save.h)
VANILLA_SIGNATURE = 0x08012025          # FireRed SECTOR_SIGNATURE; CFRU's FILE_SIGNATURE
KNOWN_SIGNATURES = {                    # CUSTOM_FILE_SIGNATURE values seen in released hacks
    0x01121999: "Pokémon Unbound (CFRU CUSTOM_FILE_SIGNATURE, gemessen an Unbound-Spielständen)",
}
SECTOR = 0x1000
SECTORS_PER_SLOT = 14
FOOTER = 0xFF4                          # id u16, checksum u16, signature u32, counter u32
FRLG_SECTOR_DATA = 0xF80                # pokefirered SECTOR_DATA_SIZE 3968
CFRU_SECTOR_DATA = 0xFF0                # CFRU SECTOR_DATA_SIZE: whole sectors, the tails hold the "parasite" block
# checksum length per section id 0..13
FRLG_SECTION_SIZES = (0xF24,) + (0xF80,) * 3 + (0xEE8,) + (0xF80,) * 8 + (0x7D0,)   # SaveBlock2 0xF24, SaveBlock1 0x3D68
CFRU_SECTION_SIZES = (0xF24,) + (0xFF0,) * 3 + (0xD98,) + (0xFF0,) * 8 + (0x450,)   # gSaveSectionOffsets in src/save.c
SAVEBLOCK1_FLAGS = 0xEE0                # pokefirered SaveBlock1.flags, also in the ROM header (flagsOffset)
SAVEBLOCK1_VARS = 0x1000                # pokefirered SaveBlock1.vars

# ---------------------------------------------------------------- ROM header tables (pokefirered rom_header_gf.c)
# Offsets of table pointers in the GF header behind the cartridge header. CFRU repoints several of them; its
# ``repointall`` lists 0x1C0 (gAbilityNames) and 0x1CC (gBattleMoves), ``repoints`` 0x1C4 (gAbilityDescriptions).
HEADER_TABLES = {
    "mon_front_pics": 0x128, "mon_back_pics": 0x12C, "mon_palettes": 0x130, "mon_shiny_palettes": 0x134,
    "mon_icons": 0x138, "mon_icon_palette_ids": 0x13C, "mon_icon_palettes": 0x140,
    "species_names": 0x144, "move_names": 0x148, "decorations": 0x14C,
    "species_info": 0x1BC, "ability_names": 0x1C0, "ability_descriptions": 0x1C4, "items": 0x1C8,
    "battle_moves": 0x1CC, "ball_gfx": 0x1D0, "ball_palettes": 0x1D4, "move_descriptions": 0x1FC,
}
HEADER_VALUES = {"flags_offset": 0x150, "vars_offset": 0x154, "pokedex_count": 0x170,
                 "saveblock2_size": 0x188, "saveblock1_size": 0x18C}
# further code places that hold a table pointer (``repoints``), for tables the header does not carry
CODE_POINTERS = {
    "move_descriptions": (0x0E5440, 0x137BC8),
    "ability_descriptions": (0x1367A8,),
    "type_names": (0x0D8510, 0x11972C, 0x11977C),
    "move_names": (0x04EF84,),
    "save_section_offsets": (0x0DA23C,),
}
VANILLA_END = 0x720000   # FireRed 1.0 data ends below this; a table pointer above it was moved by the engine

# ---------------------------------------------------------------- engine flags and variables (src/config.h)
# Default numbers. A hack may move them; the studio shows them as "CFRU-Standard".
FLAGS = {
    0x82F: ("FLAG_RUNNING_ENABLED", "Rennen nur, wenn gesetzt"),
    0x900: ("FLAG_INVERSE", "alle Kämpfe als Umkehrkampf"),
    0x901: ("FLAG_SKY_BATTLE", "nächster Kampf nach Himmelskampf-Regeln"),
    0x902: ("FLAG_NO_CATCHING", "Fangen im Kampf gesperrt"),
    0x903: ("FLAG_NO_RUNNING", "Fliehen im Kampf gesperrt"),
    0x904: ("FLAG_NO_CATCHING_AND_RUNNING", "Fangen und Fliehen gesperrt"),
    0x905: ("FLAG_CATCH_TRAINERS_POKEMON", "Trainer-Pokémon fangbar"),
    0x906: ("FLAG_EXP_SHARE", "EP-Teiler (Gen 6+) an"),
    0x907: ("FLAG_DOUBLE_BATTLE", "nächster Kampf als Doppelkampf, wenn möglich"),
    0x908: ("FLAG_TAG_BATTLE", "vom Spiel gesetzt: Tag-Kampf"),
    0x909: ("FLAG_TWO_OPPONENTS", "vom Spiel gesetzt: zwei Gegner"),
    0x90A: ("FLAG_ACTIVATE_TUTORIAL", "Eichs Kampf-Tutorial in jedem Kampf"),
    0x90B: ("FLAG_WILD_CUSTOM_MOVES", "wilde Pokémon mit eigenen Attacken"),
    0x90C: ("FLAG_SMART_WILD", "wilde Pokémon kämpfen klug (wird nach dem Kampf gelöscht)"),
    0x90D: ("FLAG_SCALE_WILD_POKEMON_LEVELS", "wilde Level an das Team angepasst"),
    0x90E: ("FLAG_SCALE_TRAINER_LEVELS", "Trainer-Level an das Team angepasst"),
    0x90F: ("FLAG_HIDDEN_ABILITY", "wilde Pokémon mit versteckter Fähigkeit"),
    0x910: ("FLAG_DOUBLE_WILD_BATTLE", "wilde Doppelkämpfe"),
    0x911: ("FLAG_NO_RANDOM_WILD_ENCOUNTERS", "keine zufälligen wilden Begegnungen"),
    0x912: ("FLAG_REMOVE_EVO_ITEM", "vom Spiel gesetzt: Entwicklungs-Item entfernen"),
    0x913: ("FLAG_SHINY_CREATION", "nächster Gegner schillernd"),
    0x914: ("FLAG_AUTO_RUN", "Auto-Rennen (L-Taste)"),
    0x915: ("FLAG_DISABLE_BAG", "Beutel im Kampf gesperrt"),
    0x916: ("FLAG_MOVE_RELEARNER_IGNORE_LEVEL", "Attacken-Erinnerer zeigt alle Level-Attacken"),
    0x917: ("FLAG_EGG_MOVE_RELEARNER", "Attacken-Erinnerer lädt Ei-Attacken"),
    0x918: ("FLAG_DYNAMAX_BATTLE", "Dynamaximieren erlaubt"),
    0x919: ("FLAG_RAID_BATTLE", "Raid-Kämpfe"),
    0x91A: ("FLAG_RAID_BATTLE_NO_FORCE_END", "Raid ohne Zwangsende"),
    0x91B: ("FLAG_SYS_BAG_HIDE", "Beutel im Startmenü aus"),
    0x91C: ("FLAG_SYS_PLAYER_HIDE", "Spielerkarte im Startmenü aus"),
    0x91D: ("FLAG_SYS_SAVE_HIDE", "Speichern im Startmenü aus"),
    0x91E: ("FLAG_SYS_DEXNAV", "DexNav im Startmenü"),
    0x91F: ("FLAG_BIKE_TURBO_BOOST", "Rad extra schnell"),
    0x920: ("FLAG_LONG_PEDOMETER", "Schrittzähler 32 Bit"),
    0x921: ("FLAG_MED_PEDOMETER", "Schrittzähler 16 Bit"),
    0x922: ("FLAG_SMALL_PEDOMETER_1", "Schrittzähler 8 Bit (1)"),
    0x923: ("FLAG_SMALL_PEDOMETER_2", "Schrittzähler 8 Bit (2)"),
    0x925: ("FLAG_FAST_BATTLE_MESSAGES", "Kampftexte ohne Wartezeit"),
    0x926: ("FLAG_FOLLOWER_IGNORE_ACTIVE_SCRIPT", "Begleiter bewegt sich auch in Skripten"),
    0x927: ("FLAG_KEEP_CONSUMABLE_ITEMS", "verbrauchte Items nach dem Kampf zurück"),
    0x928: ("FLAG_GIGANTAMAXABLE", "neue Pokémon gigadynamaxfähig"),
    0x929: ("FLAG_SURF_TURBO_BOOST", "Surfen extra schnell"),
    0x92A: ("FLAG_UNLOCKED_DEXNAV_HELD_ITEMS", "DexNav zeigt getragene Items"),
    0x930: ("FLAG_BATTLE_FACILITY", "Kampfanlage aktiv"),
}
DAILY_FLAGS = (0xE00, 0xEFF)   # FLAG_DAILY_EVENTS_START .. +0xFF, cleared every new day
VARS = {
    0x5000: ("VAR_TERRAIN", "Feld für den nächsten Kampf"),
    0x5001: ("VAR_TOTEM", "Totem-Boost (bis 0x5004)"),
    0x5006: ("VAR_BACKSPRITE_SWITCH", "Rückenbild des Spielers"),
    0x5008: ("VAR_SWARM_INDEX", "vom Spiel gesetzt: Schwarm"),
    0x5009: ("VAR_SWARM_DAILY_EVENT", "vom Spiel gesetzt: Schwarm des Tages (2 Variablen)"),
    0x500B: ("VAR_DEFAULT_WALKING_SCRIPT", "Lauf-Skript (JPAN)"),
    0x500C: ("VAR_DEXNAV", "vom Spiel gesetzt: DexNav-Ziel"),
    0x500D: ("VAR_STATUS_INDUCER", "Status wilder Pokémon"),
    0x500E: ("VAR_RAID_PARTNER_RANDOM_NUM", "Raid-Partner des Tages"),
    0x5010: ("VAR_SECOND_OPPONENT", "zweiter Gegner (Multi-Kampf)"),
    0x5011: ("VAR_PARTNER", "Partner (Multi-Kampf)"),
    0x5012: ("VAR_PARTNER_BACKSPRITE", "Rückenbild des Partners"),
    0x5015: ("VAR_BATTLE_FACILITY_POKE_NUM", "Kampfanlage: Anzahl"),
    0x5016: ("VAR_BATTLE_FACILITY_POKE_LEVEL", "Kampfanlage: Level"),
    0x5017: ("VAR_BATTLE_FACILITY_BATTLE_TYPE", "Kampfanlage: Kampfart"),
}

# ---------------------------------------------------------------- the engine's own texts (strings/ in the repo)
# Groups of English text the engine inserts itself. A translation of a CFRU hack covers them besides the game's
# texts; the names help to sort what a text scan finds outside the vanilla text areas.
STRING_GROUPS = (
    "ability_descriptions", "ability_name_table", "ability_strings", "attack_descriptions", "attack_name_table",
    "dexnav", "entry_hazards_strings", "frontier_records", "frontier_trainer_names", "frontier_trainer_text",
    "general_battle_script_strings", "general_battle_strings", "instant_text", "move_menu_strings",
    "overworld_strings", "party_menu", "raid_battle", "scrolling_multichoice", "start_menu",
    "trainer_sliding_strings", "type_names", "z_move_names",
)

# CFRU's walk-through-walls hook (used by the studio's built-in cheat): a code pattern only CFRU inserts
HOOK_PATTERN = bytes.fromhex("0448814203D0C0200001")


# ---------------------------------------------------------------- readers
def _ptr(rom: bytes, off: int) -> int:
    if off < 0 or off + 4 > len(rom):
        return -1
    v = struct.unpack_from("<I", rom, off)[0]
    return v - 0x08000000 if 0x08000000 <= v < 0x0A000000 and v - 0x08000000 < len(rom) else -1


def header(rom: bytes) -> dict:
    """The GF header of a FireRed-based ROM: table locations (ROM offsets) and save offsets."""
    tables = {k: _ptr(rom, off) for k, off in HEADER_TABLES.items()}
    values = {k: struct.unpack_from("<I", rom, off)[0] if off + 4 <= len(rom) else None
              for k, off in HEADER_VALUES.items()}
    return {"tables": tables, "values": values}


def tables(rom: bytes) -> dict:
    """Where this ROM keeps its tables: the header pointer, plus every code place CFRU repoints, with a note
    whether they agree and whether the table was moved behind the vanilla data."""
    out = {}
    h = header(rom)["tables"]
    for name in sorted(set(HEADER_TABLES) | set(CODE_POINTERS)):
        seen = []
        if name in HEADER_TABLES:
            seen.append(("header", HEADER_TABLES[name], h[name]))
        for off in CODE_POINTERS.get(name, ()):
            seen.append(("code", off, _ptr(rom, off)))
        found = [s[2] for s in seen if s[2] >= 0]
        value = max(set(found), key=found.count) if found else -1
        out[name] = {"offset": value, "moved": value >= VANILLA_END, "agree": len(set(found)) <= 1,
                     "places": [{"kind": k, "at": at, "points_to": v} for k, at, v in seen]}
    return out


def detect(rom: bytes) -> dict:
    """How sure we are that ``rom`` is a CFRU hack. Score 0 means "no"; each piece of evidence adds to it."""
    ev, score = [], 0
    code = rom[0xAC:0xB0].decode("ascii", "replace") if len(rom) >= 0xB0 else ""
    if code != BASE_CODE:
        return {"score": 0, "evidence": [f"Spielkennung {code or '?'}: CFRU baut nur auf {BASE_CODE} (FireRed US) auf"]}
    ev.append("Spielkennung BPRE")
    score += 1
    moved = [k for k, v in tables(rom).items() if v["moved"]]
    if moved:
        score += 2
        ev.append("Tabellen hinter den Originaldaten: " + ", ".join(moved))
    i = rom.find(HOOK_PATTERN)
    if i >= 0:
        score += 3
        ev.append(f"CFRU-Code-Muster bei 0x{i:07X}")
    if len(rom) > 0x1000000:
        score += 1
        ev.append(f"ROM {len(rom) // 0x100000} MB (erweitert)")
    return {"score": score if score > 1 else 0, "evidence": ev}


def save_engine(data: bytes) -> dict:
    """Which save layout a Gen-3 FireRed-family save uses: vanilla FRLG or CFRU, judged by signature and checksums.

    Returns the newer slot, the signature found, the engine, the section size table that fits and how many of the
    14 sections pass it. Never raises on junk."""
    if len(data) < 2 * SECTORS_PER_SLOT * SECTOR:
        return {"engine": None, "why": "zu klein für zwei Spielstand-Slots"}
    slots = {}
    for slot in (0, 1):
        found = {}
        for i in range(SECTORS_PER_SLOT):
            o = (slot * SECTORS_PER_SLOT + i) * SECTOR
            sid, chk, sig, counter = struct.unpack_from("<HHII", data, o + FOOTER)
            if (sig == VANILLA_SIGNATURE or sig in KNOWN_SIGNATURES) and sid < SECTORS_PER_SLOT:
                found[sid] = (chk, sig, counter, o)
        if found:
            slots[slot] = (max(v[2] for v in found.values()), found)
    if not slots:
        return {"engine": None, "why": "keine bekannte Sektor-Signatur"}
    slot, (counter, found) = max(slots.items(), key=lambda kv: kv[1][0])
    sigs = {v[1] for v in found.values()}

    def passing(sizes):
        n = 0
        for sid, (chk, _sig, _c, o) in found.items():
            body = data[o:o + sizes[sid]]
            total = sum(struct.unpack_from(f"<{len(body) // 4}I", body)) & 0xFFFFFFFF
            n += (((total >> 16) + total) & 0xFFFF) == chk
        return n
    frlg, cfru = passing(FRLG_SECTION_SIZES), passing(CFRU_SECTION_SIZES)
    custom = sorted(s for s in sigs if s != VANILLA_SIGNATURE)
    engine = "cfru" if custom or cfru > frlg else "frlg"
    return {"engine": engine, "slot": slot, "counter": counter, "sections": len(found),
            "signature": f"0x{(custom or [VANILLA_SIGNATURE])[0]:08X}",
            "signature_note": KNOWN_SIGNATURES.get(custom[0], "eigene Signatur") if custom else "FireRed-Standard",
            "sizes": "CFRU" if engine == "cfru" else "FRLG",
            "checksums_ok": cfru if engine == "cfru" else frlg}


def flag_info(flag: int) -> dict | None:
    """Name and meaning of an engine flag in CFRU's default configuration, if it is one."""
    if flag in FLAGS:
        name, what = FLAGS[flag]
        return {"name": name, "bedeutung": what, "quelle": "CFRU-Standard (src/config.h)"}
    if DAILY_FLAGS[0] <= flag <= DAILY_FLAGS[1]:
        return {"name": f"FLAG_DAILY_EVENTS_START+0x{flag - DAILY_FLAGS[0]:02X}",
                "bedeutung": "Tages-Flag, wird jeden neuen Tag gelöscht", "quelle": "CFRU-Standard (src/config.h)"}
    return None


def profile() -> dict:
    """The profile as plain data, for the studio and for documentation."""
    return {
        "name": NAME, "quelle": SOURCE, "basis": BASE_CODE,
        "speicher": {"signatur_standard": f"0x{VANILLA_SIGNATURE:08X}",
                     "bekannte_signaturen": {f"0x{k:08X}": v for k, v in KNOWN_SIGNATURES.items()},
                     "sektordaten": f"0x{CFRU_SECTOR_DATA:X}",
                     "abschnitte": [f"0x{s:X}" for s in CFRU_SECTION_SIZES],
                     "flags": f"SaveBlock1+0x{SAVEBLOCK1_FLAGS:X}", "variablen": f"SaveBlock1+0x{SAVEBLOCK1_VARS:X}"},
        "kopf_tabellen": {k: f"0x{v:03X}" for k, v in HEADER_TABLES.items()},
        "code_zeiger": {k: [f"0x{o:06X}" for o in v] for k, v in CODE_POINTERS.items()},
        "flags": {f"0x{k:03X}": {"name": n, "bedeutung": d} for k, (n, d) in FLAGS.items()},
        "tages_flags": f"0x{DAILY_FLAGS[0]:03X}-0x{DAILY_FLAGS[1]:03X}",
        "variablen": {f"0x{k:04X}": {"name": n, "bedeutung": d} for k, (n, d) in VARS.items()},
        "texte": list(STRING_GROUPS),
    }
