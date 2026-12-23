"""Woogles.io ratings, fetched on demand and stored on each player.

Woogles has no published API for outside apps. This calls the same endpoint its own site uses
(user_service.ProfileService/GetRatings, a Connect RPC taking a username), so it can change without notice:
every failure is reported per player and never stops the page.
"""
import http.client
import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime

RATINGS_URL = "https://woogles.io/api/user_service.ProfileService/GetRatings"
DEFAULT_POOL = "CSW24.classic.regular"  # lexicon.variant.speed; over 14 minutes a side counts as "regular"
POOL_RE = re.compile(r"^[A-Za-z0-9_]+\.[a-z0-9_]+\.[a-z]+$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
TIMEOUT = 8  # per request
BUDGET = 20  # for a whole refresh: the Vercel function stops at 30 s, and what arrived must still be saved
WORKERS = 10


class WooglesError(Exception):
    pass


def clean_username(value: str | None) -> str | None:
    """'' clears it; a profile link or @name is accepted and reduced to the name."""
    value = (value or "").strip()
    if not value:
        return None
    value = value.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
    if not USERNAME_RE.match(value):
        raise ValueError(f"“{value}” isn't a Woogles username (letters, digits, - and _ only).")
    return value


def clean_pool(value: str | None) -> str:
    value = (value or "").strip() or DEFAULT_POOL
    if not POOL_RE.match(value):
        raise ValueError("The Woogles rating pool looks like CSW24.classic.regular.")
    return value


def parse(body) -> dict:
    """{"json": "{\"Data\": {pool: {r, rd, ...}}}"} -> {pool: {"r": int, "rd": int}}.

    A player with no rated games yet has no Data (or an empty one): that is {} and fine. Anything else that
    isn't this shape raises ValueError, so a broken answer never replaces ratings already stored."""
    if not isinstance(body, dict) or "json" not in body:
        raise ValueError("no ratings field")
    data = json.loads(body["json"]) if body["json"] else {}
    if not isinstance(data, dict):
        raise ValueError("ratings aren't an object")
    pools = data.get("Data") or {}
    if not isinstance(pools, dict):
        raise ValueError("Data isn't an object")
    return {pool: {"r": int(round(float(v["r"]))), "rd": int(round(float(v.get("rd", 0))))}
            for pool, v in pools.items() if isinstance(v, dict) and "r" in v}


def fetch(username: str, opener=urllib.request.urlopen) -> dict:
    req = urllib.request.Request(RATINGS_URL, data=json.dumps({"username": username}).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "Bracketeer"})
    try:
        with opener(req, timeout=TIMEOUT) as resp:
            return parse(json.loads(resp.read().decode()))
    except urllib.error.HTTPError as e:
        if e.code == 404 or "not found" in _error_message(e):
            raise WooglesError(f"no Woogles user “{username}”") from e
        raise WooglesError(f"Woogles answered {e.code}") from e
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
        raise WooglesError("Woogles didn't answer") from e
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise WooglesError("Woogles sent ratings in a form Bracketeer doesn't understand") from e


def _error_message(e) -> str:
    """Connect errors come back as {"code": ..., "message": "user not found"}."""
    try:
        return str(json.loads(e.read().decode()).get("message", "")).lower()
    except (ValueError, AttributeError, OSError):
        return ""


def refresh(players, fetcher=None) -> tuple[int, list[str]]:
    """Fetch every player's ratings (a few at a time) and store them. Returns (updated, errors)."""
    fetcher = fetcher or fetch
    todo = [pl for pl in players if pl.woogles_username]
    if not todo:
        return 0, []
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    futures = [pool.submit(_try, fetcher, pl.woogles_username) for pl in todo]
    wait(futures, timeout=BUDGET)
    pool.shutdown(wait=False, cancel_futures=True)  # don't hold the request open for stragglers
    results = [f.result() if f.done() else (None, "Woogles was too slow; fetch again") for f in futures]
    now, updated, errors = datetime.now(UTC), 0, []
    for pl, (ratings, err) in zip(todo, results, strict=True):
        if err:
            errors.append(f"{pl.name}: {err}")
            continue
        pl.woogles_ratings, pl.woogles_fetched_at = ratings, now
        updated += 1
    return updated, errors


def _try(fetcher, username):
    try:
        return fetcher(username), None
    except WooglesError as e:
        return None, str(e)
    except Exception:  # noqa: BLE001 - one player's surprise must not lose everyone else's ratings
        return None, "unexpected error"


def rating(player, pool: str) -> dict | None:
    """The stored {"r", "rd"} for that pool, or None."""
    if player is None or not player.woogles_ratings:
        return None
    return player.woogles_ratings.get(pool)


def pool_for(t) -> str:
    """The tournament's pool, or the default if the stored one isn't valid (e.g. from an edited backup)."""
    try:
        return clean_pool(t.setting("woogles_pool"))
    except (ValueError, TypeError, AttributeError):
        return DEFAULT_POOL


def public_ratings(t, participants) -> dict | None:
    """{participant id: Woogles rating} for the public pages, or None when the column shouldn't show.

    Shows for Scrabble when the TD hasn't switched it off and at least one player has a rating in the
    tournament's pool. One query for every player, so a long standings table stays one round trip."""
    if t.sport != "scrabble" or not t.setting("woogles_public", True):
        return None
    from .models import Player
    ids = {p.player_id for p in participants if p.player_id}
    if not ids:
        return None
    pool = pool_for(t)
    by_player = {}
    for pl in Player.query.filter(Player.id.in_(ids)):
        r = rating(pl, pool)
        by_player[pl.id] = r.get("r") if isinstance(r, dict) else None
    out = {p.id: by_player.get(p.player_id) for p in participants}
    return out if any(v is not None for v in out.values()) else None
