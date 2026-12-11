"""Local test server: ``python -m glyphwerk.hosted --config server.json [--fake-login]``.

Binds 127.0.0.1 only. ``--fake-login`` replaces Discord with a local page that logs in
as a member or a non-member, so the flow can be clicked through without an OAuth app.
A real server runs the WSGI factory ``glyphwerk.hosted.app:from_env()`` behind HTTPS.
"""

from __future__ import annotations

import argparse
import os
from wsgiref.simple_server import make_server

from glyphwerk.hosted.app import make_app
from glyphwerk.hosted.config import ConfigError, load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m glyphwerk.hosted", description=__doc__.splitlines()[0])
    parser.add_argument("--config", required=True, help="server config JSON (see examples/hosted/server.json)")
    parser.add_argument("--port", type=int, default=8790, help="local port (default 8790)")
    parser.add_argument("--fake-login", action="store_true",
                        help="log in without Discord (local test server only)")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config, os.environ)
        app = make_app(config, fake_login=args.fake_login)
    except ConfigError as exc:
        parser.error(str(exc))
    print(f"Glyphwerk workshop (prototype) on {config.public_origin}{config.base_path}/ - Ctrl+C stops it")
    with make_server("127.0.0.1", args.port, app) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
