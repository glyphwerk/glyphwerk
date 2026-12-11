"""Decomp projects in Glyphwerk: open a pokeemerald, pokeemerald-expansion or pokefirered folder and read its data
from the source files instead of a ROM.

* :mod:`glyphwerk.decomp.project` - detect the kind of project, cached access, build on request
* :mod:`glyphwerk.decomp.items` - ``src/data/items.h`` or ``items.json``
* :mod:`glyphwerk.decomp.trainers` - ``src/data/trainers.party`` or ``trainers.h`` + ``trainer_parties.h``
* :mod:`glyphwerk.decomp.maps` - ``data/maps/*/map.json`` in Porymap's layout
* :mod:`glyphwerk.decomp.texts` - ``.string`` texts, poryscript ``text`` blocks, ``src/strings.c``, with the person
  or sign that shows each text
* :mod:`glyphwerk.decomp.build` - ``make``, only when the user asks for it
* :mod:`glyphwerk.decomp.cparse` - the small C initializer reader behind items and trainers

Nothing here compiles, runs project code or writes into the project folder; only the build button runs ``make``.
"""

from glyphwerk.decomp.project import KINDS, DecompProject, NotADecomp, detect

__all__ = ["KINDS", "DecompProject", "NotADecomp", "detect"]
