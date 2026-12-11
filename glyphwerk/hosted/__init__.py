"""Hosted workshop: access layer prototype (Discord login, membership gate, hack and language).

Status: prototype structure, not deployed. It covers tasks 8 and 9 of
docs/HOSTED_WORKSHOP.md as far as access goes:

* ``config``  - one JSON file lists the hacks and their languages (one atlas each);
  the Discord client secret is never part of it.
* ``store``   - the workshop store: accounts, hashed sessions, OAuth states, rate limits.
* ``discord`` - the OAuth flow with the scopes ``identify`` and ``guilds.members.read``;
  only members of the configured Discord server get in.
* ``app``     - a WSGI app: login, logout, ``/api/me``, the hack list, a read-only status
  per hack and language, and a small page to pick both.

Run it locally with ``python -m glyphwerk.hosted --config examples/hosted/server.json``.
See docs/HOSTED_ACCESS.md.
"""
