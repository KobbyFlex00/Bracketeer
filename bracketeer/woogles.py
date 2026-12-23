"""Woogles.io ratings, fetched on demand and stored on each player.

Woogles has no published API for outside apps. This calls the same endpoint its own site uses
(user_service.ProfileService/GetRatings, a Connect RPC taking a username), so it can change without notice:
every failure is reported per player and never stops the page.
"""
import json
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

RATINGS_URL = "https://woogles.io/api/user_service.ProfileService/GetRatings"
DEFAULT_POOL = "CSW24.classic.regular"  # lexicon.variant.speed; over 14 minutes a side counts as "regular"
POOL_RE = re.compile(r"^[A-Za-z0-9_]+\.[a-z0-9_]+\.[a-z]+$")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
TIMEOUT = 8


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


def parse(body: dict) -> dict:
    """{"json": "{\"Data\": {pool: {r, rd, ...}}}"} -> {pool: {"r": int, "rd": int}}."""
    raw = body.get("json")
    data = json.loads(raw) if raw else {}
    pools = (data or {}).get("Data") or {}
    return {pool: {"r": int(round(v["r"])), "rd": int(round(v.get("rd", 0)))}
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
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise WooglesError("Woogles didn't answer") from e
    except (ValueError, KeyError, TypeError) as e:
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
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda pl: _try(fetcher, pl.woogles_username), todo))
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


def rating(player, pool: str) -> dict | None:
    """The stored {"r", "rd"} for that pool, or None."""
    if player is None or not player.woogles_ratings:
        return None
    return player.woogles_ratings.get(pool)
