"""Discord login: authorize URL, code exchange and the membership check.

Scopes are ``identify`` (who is logging in) and ``guilds.members.read`` (is this
account a member of the configured server). The access token is used for those two
calls and then dropped; it is never stored. Membership is checked at every login, so a
member who leaves the server loses access when the session ends.

``opener`` is injectable: tests pass a fake that answers like Discord, so no test
touches the network.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from glyphwerk.hosted.config import Config

API = "https://discord.com/api/v10"
AUTHORIZE = "https://discord.com/oauth2/authorize"
SCOPES = ("identify", "guilds.members.read")
USER_AGENT = "GlyphwerkWorkshop/0.1"


class LoginError(ValueError):
    pass


@dataclass(frozen=True)
class DiscordUser:
    id: str
    name: str
    member: bool


Opener = Callable[[Request], object]


def authorize_url(config: Config, state: str) -> str:
    return AUTHORIZE + "?" + urlencode({
        "response_type": "code", "client_id": config.discord.client_id,
        "redirect_uri": config.redirect_uri, "scope": " ".join(SCOPES), "state": state})


def _json(opener: Opener, request: Request) -> object:
    with opener(request) as response:
        return json.load(response)


def exchange_code(config: Config, code: str, *, opener: Opener = urlopen) -> DiscordUser:
    """Trade the callback code for a token, read the user and the membership."""
    body = urlencode({"grant_type": "authorization_code", "code": code,
                      "redirect_uri": config.redirect_uri, "client_id": config.discord.client_id,
                      "client_secret": config.discord.client_secret}).encode("ascii")
    token = _json(opener, Request(API + "/oauth2/token", data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT}))
    if not isinstance(token, dict) or str(token.get("token_type", "")).lower() != "bearer":
        raise LoginError("Discord did not confirm the login")
    if not set(SCOPES) <= set(str(token.get("scope", "")).split()):
        raise LoginError("Discord granted fewer rights than the workshop needs")
    auth = {"Authorization": "Bearer " + str(token.get("access_token", "")), "User-Agent": USER_AGENT}
    profile = _json(opener, Request(API + "/users/@me", headers=auth))
    user_id = str(profile.get("id", "")) if isinstance(profile, dict) else ""
    if not re.fullmatch(r"\d{15,25}", user_id):
        raise LoginError("Discord sent no valid account id")
    name = str(profile.get("global_name") or profile.get("username") or "Trainer")[:80]
    try:
        member = _json(opener, Request(f"{API}/users/@me/guilds/{config.discord.guild_id}/member",
                                       headers=auth))
        is_member = isinstance(member, dict) and bool(member.get("joined_at"))
    except HTTPError as error:
        if error.code != 404:          # 404: not a member of that server
            raise
        is_member = False
    return DiscordUser(user_id, name, is_member)
