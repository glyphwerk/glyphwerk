"""Glyphwerk Studio for the desktop: play, inspect and edit a GBA ROM hack in one window.

``glyphwerk desk`` starts a local server on 127.0.0.1 and opens it as an app window (Edge/Chrome ``--app``).
Parts:

* :mod:`glyphwerk.desk.emu` - the built-in emulator (libmgba in process): frames, keys, states, RAM, live ROM patches
* :mod:`glyphwerk.desk.saves` - save hopping: scan a folder, read every Gen-3 save, say which ones fit the ROM
* :mod:`glyphwerk.desk.cheats` - developer cheats: formats, safety levels, per-hack cheat profiles, RAM search
* :mod:`glyphwerk.desk.tables` - the game's own tables (items, prices, shops, names) found from the ROM header
* :mod:`glyphwerk.desk.pokeapi` - official names from PokeAPI's data, for consistency checks
* :mod:`glyphwerk.desk.hackprofile` - one profile per ROM hack: identity, language profiles, cheats, save folders
* :mod:`glyphwerk.desk.app` - the HTTP API and the window

The emulator needs the libmgba Python binding (``mgba``); everything else is the standard library.
No ROM, save or game text is ever written into this package or the repository.
"""
