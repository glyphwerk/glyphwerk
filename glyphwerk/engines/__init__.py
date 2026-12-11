"""Engine profiles for binary ROM hacks.

A binary hack has no source tree, so the studio has to know what the engine did to the base game: where it moved
the tables, how it lays out the save, which flags and variables it reserves for itself. An engine profile holds
those facts, each with the public source it comes from, and a ``detect`` function that says how sure it is that a
given ROM uses the engine.

* :mod:`glyphwerk.engines.cfru` - the Complete Fire Red Upgrade (CFRU), the engine of Pokémon Unbound and many
  other FireRed hacks

No engine code is shipped or run; the profiles are plain data plus readers.
"""

from __future__ import annotations

from glyphwerk.engines import cfru

PROFILES = {"cfru": cfru}


def detect(rom: bytes) -> dict:
    """The best matching engine profile for a ROM, or ``{"engine": None}`` with the reasons."""
    best = {"engine": None, "score": 0, "evidence": []}
    for name, mod in PROFILES.items():
        res = mod.detect(rom)
        if res["score"] > best["score"]:
            best = dict(res, engine=name)
    return best
