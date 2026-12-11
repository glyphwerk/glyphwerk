"""Server configuration: hacks, languages and the Discord login, without the client secret.

The secret is read from a file whose path comes from the environment
(``GLYPHWERK_DISCORD_CLIENT_SECRET_FILE``), so it never sits in a config file that
could end up in a repository. A config that contains a ``client_secret`` key is refused.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

FORMAT = "glyphwerk-hosted/0"
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
LANGUAGE = re.compile(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

ENV_CLIENT_ID = "GLYPHWERK_DISCORD_CLIENT_ID"
ENV_SECRET_FILE = "GLYPHWERK_DISCORD_CLIENT_SECRET_FILE"
ENV_GUILD_ID = "GLYPHWERK_DISCORD_GUILD_ID"
ENV_ORIGIN = "GLYPHWERK_PUBLIC_ORIGIN"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Language:
    code: str
    atlas: Path | None


@dataclass(frozen=True)
class Hack:
    id: str
    name: str
    base_game: str
    languages: tuple[Language, ...]

    def language(self, code: str) -> Language | None:
        return next((lang for lang in self.languages if lang.code == code), None)


@dataclass(frozen=True)
class Discord:
    client_id: str
    client_secret: str
    guild_id: str
    guild_invite: str

    @property
    def configured(self) -> bool:
        return self.client_id.isdigit() and self.guild_id.isdigit() and bool(self.client_secret)


@dataclass(frozen=True)
class Config:
    public_origin: str
    base_path: str
    store: Path
    discord: Discord
    hacks: tuple[Hack, ...]

    @property
    def host(self) -> str:
        return urlsplit(self.public_origin).netloc.lower()

    @property
    def loopback(self) -> bool:
        """True for a local test server: cookies then work without HTTPS."""
        parts = urlsplit(self.public_origin)
        return parts.scheme == "http" and (parts.hostname or "") in LOOPBACK_HOSTS

    @property
    def redirect_uri(self) -> str:
        return self.public_origin + self.base_path + "/auth/discord/callback"

    def hack(self, hack_id: str) -> Hack | None:
        return next((hack for hack in self.hacks if hack.id == hack_id), None)


def _text(data: Mapping, key: str, where: str, *, required: bool = True) -> str:
    value = data.get(key, "")
    if not isinstance(value, str):
        raise ConfigError(f"{where}.{key} must be text")
    if required and not value.strip():
        raise ConfigError(f"{where}.{key} is missing")
    return value.strip()


def _origin(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme not in {"https", "http"} or not parts.netloc or parts.path not in {"", "/"} \
            or parts.query or parts.fragment:
        raise ConfigError(f"public_origin must be scheme://host[:port], not {value!r}")
    if parts.scheme == "http" and (parts.hostname or "") not in LOOPBACK_HOSTS:
        raise ConfigError("public_origin must use https outside a local test server")
    return f"{parts.scheme}://{parts.netloc}".lower()


def _base_path(value: str) -> str:
    value = value.rstrip("/")
    if value and (not value.startswith("/") or not re.fullmatch(r"(/[a-z0-9-]+)+", value)):
        raise ConfigError(f"base_path must look like /werkstatt, not {value!r}")
    return value


def _hacks(rows: object, root: Path) -> tuple[Hack, ...]:
    if not isinstance(rows, list) or not rows:
        raise ConfigError("hacks: at least one hack is needed")
    hacks: list[Hack] = []
    for number, row in enumerate(rows, 1):
        where = f"hacks[{number}]"
        if not isinstance(row, Mapping):
            raise ConfigError(f"{where} must be an object")
        hack_id = _text(row, "id", where)
        if not SLUG.fullmatch(hack_id):
            raise ConfigError(f"{where}.id {hack_id!r}: lower-case letters, digits and '-' only")
        languages: list[Language] = []
        for lang_row in row.get("languages") or []:
            if not isinstance(lang_row, Mapping):
                raise ConfigError(f"{where}.languages: each entry is an object")
            code = _text(lang_row, "code", where + ".languages")
            if not LANGUAGE.fullmatch(code):
                raise ConfigError(f"{where}: language code {code!r} is not like 'de' or 'pt-BR'")
            atlas = _text(lang_row, "atlas", where + ".languages", required=False)
            languages.append(Language(code, (root / atlas) if atlas else None))
        if not languages:
            raise ConfigError(f"{where}: at least one language is needed")
        if len({lang.code for lang in languages}) != len(languages):
            raise ConfigError(f"{where}: a language is listed twice")
        hacks.append(Hack(hack_id, _text(row, "name", where), _text(row, "base_game", where, required=False),
                          tuple(languages)))
    if len({hack.id for hack in hacks}) != len(hacks):
        raise ConfigError("hacks: two hacks share an id")
    return tuple(hacks)


def load_config(path: str | Path, environ: Mapping[str, str] | None = None) -> Config:
    """Read a server config. Paths inside it are relative to the config file."""
    environ = environ if environ is not None else {}
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    if not isinstance(data, Mapping) or data.get("format") != FORMAT:
        raise ConfigError(f"{path}: expected an object with \"format\": \"{FORMAT}\"")
    discord = data.get("discord") or {}
    if not isinstance(discord, Mapping):
        raise ConfigError("discord must be an object")
    if "client_secret" in discord:
        raise ConfigError("discord.client_secret does not belong in the config: put it in a file "
                          f"outside the repository and name that file in {ENV_SECRET_FILE}")
    secret = ""
    secret_file = environ.get(ENV_SECRET_FILE, "")
    if secret_file:
        try:
            secret = Path(secret_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"{ENV_SECRET_FILE}: {exc}") from exc
    root = path.parent
    return Config(
        public_origin=_origin(environ.get(ENV_ORIGIN) or _text(data, "public_origin", "config")),
        base_path=_base_path(_text(data, "base_path", "config", required=False)),
        store=root / _text(data, "store", "config"),
        discord=Discord(
            client_id=environ.get(ENV_CLIENT_ID) or _text(discord, "client_id", "discord", required=False),
            client_secret=secret,
            guild_id=environ.get(ENV_GUILD_ID) or _text(discord, "guild_id", "discord", required=False),
            guild_invite=_text(discord, "guild_invite", "discord"),
        ),
        hacks=_hacks(data.get("hacks"), root),
    )
