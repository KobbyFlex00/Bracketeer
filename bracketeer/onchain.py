"""Publishing tournament result fingerprints to the Stellar results registry (contracts/results-registry).

A finished tournament is serialised deterministically (canonical_results) and its SHA-256 is published under a
stable key. Anyone can recompute the hash from the site's data and compare it with the chain. Ratings are part of
the fingerprint, so a later change to them (an edited earlier tournament, merged profiles) shows up as a mismatch
until a new version is published; every version stays onchain.
"""
import hashlib
import json
import time
from datetime import UTC, datetime

from flask import current_app
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .extensions import db
from .models import Anchor, ChainRead, Tournament
from .ratings import career_ratings

SCHEMA = "bracketeer.results/1"
EXTEND_BATCH = 50  # the contract's per-call limit for extend()
VERIFY_CACHE_SECONDS = 60  # the public verify page reuses an onchain read this long, so visitors can't drain RPC quota
NETWORKS = {
    "testnet": ("https://soroban-testnet.stellar.org", "Test SDF Network ; September 2015"),
    "mainnet": ("", "Public Global Stellar Network ; September 2015"),  # mainnet needs a third-party RPC URL
}
EXPLORER = {"testnet": "https://stellar.expert/explorer/testnet", "mainnet": "https://stellar.expert/explorer/public"}


class OnchainError(Exception):
    pass


class VersionConflict(OnchainError):
    """The contract refused the version number: someone published in between, or a retry already landed."""


# ---------- fingerprint ----------

def _name(p):
    return {"name": p.name, "club": p.club or ""} if p else None


# Settings that only change what a page shows, never a result: kept out of the fingerprint, so changing them
# doesn't make a published tournament look edited.
DISPLAY_ONLY = frozenset({"woogles_pool", "woogles_public"})

def canonical_results(t: Tournament) -> bytes:
    """The tournament as bytes that only change when its results do. Internal database ids are left out, so a
    restored backup or another database produces the same bytes; so is the slug, which changes on rename."""
    rules = t.rules
    career = career_ratings(t.sport) if rules.has_ratings else None
    rows = rules.standings(t, career=career)
    games = sorted(
        ({"round": g.round, "stage": g.stage, "board": g.board, "p1": _name(g.p1), "p2": _name(g.p2),
          "score1": g.score1, "score2": g.score2, "spread": g.spread, "pen_winner": g.pen_winner, "result": g.result}
         for g in t.games),
        key=lambda g: (g["round"], g["board"], g["p1"]["name"], (g["p2"] or {}).get("name", "")),
    )
    payload = {
        "schema": SCHEMA,
        "tournament": {"name": t.name, "sport": t.sport, "format": t.format,
                       "held_on": t.held_on.isoformat() if t.held_on else None,
                       "settings": {k: v for k, v in (t.settings or {}).items() if k not in DISPLAY_ONLY}},
        "participants": sorted(({**_name(p), "seed_rating": p.seed_rating, "active": p.active} for p in t.participants),
                               key=lambda p: (p["name"], p["club"])),
        "games": games,
        "standings": [{"rank": r.rank, **_name(r.p), "stats": {k: v for k, v in r.stats.items()}} for r in rows],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def results_hash(t: Tournament) -> str:
    return hashlib.sha256(canonical_results(t)).hexdigest()


# ---------- configuration ----------

def _cfg(key):
    return current_app.config.get(key) or ""


def enabled() -> bool:
    """Onchain status is shown at all (a contract is configured)."""
    return bool(_cfg("STELLAR_CONTRACT_ID"))


def can_publish() -> bool:
    return enabled() and bool(_cfg("STELLAR_SECRET_KEY"))


def network() -> str:
    return _cfg("STELLAR_NETWORK") or "testnet"


def explorer_url(kind: str, ident: str) -> str:
    return f"{EXPLORER.get(network(), EXPLORER['testnet'])}/{kind}/{ident}"


# ---------- chain client ----------

class Chain:
    """The few contract calls Bracketeer makes, via stellar-sdk's ContractClient (simulate, sign, submit)."""

    def __init__(self, contract_id, rpc_url, passphrase, secret=""):
        from stellar_sdk import Keypair
        from stellar_sdk.contract import ContractClient

        self.client = ContractClient(contract_id, rpc_url, passphrase)
        self.keypair = Keypair.from_secret(secret) if secret else None

    @staticmethod
    def _translate(e: Exception) -> OnchainError:
        """SDK and network failures become OnchainError; the contract's VersionConflict (#2) keeps its own type,
        whether the simulation caught it or the transaction failed on submit after a publish raced ahead."""
        if "Error(Contract, #2)" in str(e):
            return VersionConflict(str(e))
        return OnchainError(f"Stellar call failed: {e}")

    def _read(self, fn, *args):
        try:
            return self.client.invoke(fn, list(args)).result()
        except OnchainError:
            raise
        except Exception as e:  # RPC/transport errors from stellar-sdk or the HTTP client
            raise self._translate(e) from e

    def _write(self, fn, *args, force=False):
        if self.keypair is None:
            raise OnchainError("No STELLAR_SECRET_KEY is configured, so nothing can be published.")
        try:
            tx = self.client.invoke(fn, list(args), source=self.keypair.public_key, signer=self.keypair)
            tx.sign_and_submit(force=force)
        except OnchainError:
            raise
        except Exception as e:
            raise self._translate(e) from e
        sent, done = tx.send_transaction_response, tx.get_transaction_response
        return getattr(sent, "hash", None), getattr(done, "ledger", None)

    @staticmethod
    def _record_dict(value):
        if not value:
            return None
        return {"version": value["version"], "hash": value["hash"].hex(), "ledger": value["ledger"],
                "timestamp": value["timestamp"]}

    def latest(self, key):
        from stellar_sdk import scval

        return self._record_dict(scval.to_native(self._read("latest", scval.to_string(key))))

    def get(self, key, version):
        from stellar_sdk import scval

        return self._record_dict(scval.to_native(self._read("get", scval.to_string(key), scval.to_uint32(version))))

    def versions(self, key) -> int:
        from stellar_sdk import scval

        return scval.to_native(self._read("versions", scval.to_string(key)))

    def publish(self, key, hex_hash, version):
        from stellar_sdk import scval

        return self._write("publish", scval.to_string(key), scval.to_bytes(bytes.fromhex(hex_hash)),
                           scval.to_uint32(version))

    def extend(self, key, start, end):
        from stellar_sdk import scval

        # extend changes no data, so the SDK classes it as a read call; but the TTL bump only happens when the
        # transaction is actually submitted, so force it through.
        return self._write("extend", scval.to_string(key), scval.to_uint32(start), scval.to_uint32(end), force=True)


def get_chain() -> Chain:
    """The chain client for the configured network. Tests replace this with a fake."""
    if network() not in NETWORKS:
        raise OnchainError(f"Unknown STELLAR_NETWORK {network()!r}; use one of: {', '.join(NETWORKS)}.")
    rpc, passphrase = NETWORKS[network()]
    rpc = _cfg("STELLAR_RPC_URL") or rpc
    if not rpc:
        raise OnchainError(f"Set STELLAR_RPC_URL for the {network()} network.")
    try:
        return Chain(_cfg("STELLAR_CONTRACT_ID"), rpc, passphrase, _cfg("STELLAR_SECRET_KEY"))
    except Exception:  # a malformed key or contract id; never echo the error, which can contain the secret
        raise OnchainError("STELLAR_SECRET_KEY or STELLAR_CONTRACT_ID is not valid. Check the server settings.") from None


# ---------- publish / verify / keep alive ----------

def chain_key(t: Tournament) -> str:
    """Where this tournament lives onchain: the slug it was first published under, so a rename doesn't lose it."""
    first = next((a for a in t.anchors if a.network == network() and a.contract_id == _cfg("STELLAR_CONTRACT_ID")), None)
    return first.chain_key if first else t.slug


def published(t: Tournament) -> list[Anchor]:
    """This tournament's versions on the configured network and contract, oldest first."""
    return [a for a in t.anchors if a.network == network() and a.contract_id == _cfg("STELLAR_CONTRACT_ID")]


def publish(t: Tournament, by: str = "") -> tuple[Anchor, bool]:
    """Publish the tournament's current fingerprint. Returns (anchor, created); created is False when the chain
    already holds this exact fingerprint as its latest version (publishing again is a no-op, not a new version)."""
    if not can_publish():
        raise OnchainError("Stellar publishing is not configured (STELLAR_CONTRACT_ID and STELLAR_SECRET_KEY).")
    if t.status != "finished":
        raise OnchainError("Only finished tournaments can be published. Set the status to Finished first.")
    chain, key, digest = get_chain(), chain_key(t), results_hash(t)
    latest = chain.latest(key)
    _forget(key)  # whatever happens next, the verify page should re-read the chain
    if latest:
        _backfill(t, chain, key, latest["version"])
    if latest and latest["hash"] == digest:
        return _record(t, key, latest["version"], digest, None, latest["ledger"], by), False
    version = (latest["version"] if latest else 0) + 1
    try:
        tx_hash, ledger = chain.publish(key, digest, version)
    except VersionConflict:
        # A retry whose first attempt landed, or a publish from elsewhere in between: look before deciding.
        latest = chain.latest(key)
        if not latest or latest["hash"] != digest:
            raise OnchainError("This tournament was just published from somewhere else. Reload and try again.") from None
        # This exact fingerprint is already onchain, but this call can't claim to have put it there.
        return _record(t, key, latest["version"], digest, None, latest["ledger"], by), False
    return _record(t, key, version, digest, tx_hash, ledger, by), True


def _record(t, key, version, digest, tx_hash, ledger, by) -> Anchor:
    """Save one onchain version locally. Idempotent: a version already saved (by this or a concurrent request)
    is returned, not duplicated, so recording can always be retried after a successful publish."""
    anchor = next((a for a in published(t) if a.version == version), None)
    if anchor is None:
        anchor = Anchor(tournament=t, chain_key=key, version=version, hash=digest, network=network(),
                        contract_id=_cfg("STELLAR_CONTRACT_ID"), tx_hash=tx_hash, ledger=ledger, published_by=by or "")
        db.session.add(anchor)
    elif tx_hash and not anchor.tx_hash:
        anchor.tx_hash = tx_hash
    try:
        db.session.commit()
    except IntegrityError:  # another request saved this version first
        db.session.rollback()
        db.session.expire(t, ["anchors"])
        anchor = next(a for a in published(t) if a.version == version)
    return anchor


def _backfill(t, chain, key, upto):
    """Save onchain versions 1..upto that are missing locally (e.g. a publish whose local save failed), so the
    site's history stays complete even if the results changed before anyone retried."""
    have = {a.version for a in published(t)}
    for version in range(1, upto + 1):
        if version not in have:
            rec = chain.get(key, version)
            if rec:
                _record(t, key, version, rec["hash"], None, rec["ledger"], "")


def status(t: Tournament):
    """What the site can say without asking the chain: None if nothing is published here, otherwise the latest
    published version and whether today's results still match it. Cheap enough for every tournament page."""
    if not enabled():
        return None
    versions = published(t)
    if not versions:
        return None
    latest = versions[-1]
    return {"latest": latest, "versions": versions, "matches": latest.hash == results_hash(t), "key": latest.chain_key}


def _cache():
    return current_app.extensions.setdefault("onchain_latest", {})


def _forget(key):
    """Drop the cached onchain read for this key, here and in the shared table, so the next verify re-reads."""
    _cache().pop((network(), _cfg("STELLAR_CONTRACT_ID"), key), None)
    rows = ChainRead.__table__
    _shared_write(lambda conn: conn.execute(rows.delete().where(
        rows.c.network == network(), rows.c.contract_id == _cfg("STELLAR_CONTRACT_ID"), rows.c.chain_key == key)))


def _shared_read(fn):
    """Run a chain_reads query in a savepoint. The shared cache is an optimisation: if it fails (for example the
    table isn't migrated yet) verify carries on with the per-process cache instead of failing the page."""
    try:
        with db.session.begin_nested():
            return fn()
    except SQLAlchemyError as e:
        current_app.logger.warning("Shared onchain cache unavailable, using per-process cache only: %s", e)
        return None


def _shared_write(fn):
    """Write chain_reads on a connection of its own and commit it there, so a cache write never commits (or rolls
    back) whatever the calling request has pending in its session."""
    try:
        with db.engine.begin() as conn:
            fn(conn)
    except IntegrityError:
        pass  # another instance saved the same read at the same moment; theirs is as good as ours
    except SQLAlchemyError as e:
        current_app.logger.warning("Shared onchain cache unavailable, using per-process cache only: %s", e)


def _usable(record, newest_local: int) -> bool:
    """A cached chain read is only good if it isn't older than a version this site already published. That catches
    a publish made by another server instance, which can't clear this instance's memory."""
    return (record["version"] if record else 0) >= newest_local


def verify(t: Tournament, max_age: float = VERIFY_CACHE_SECONDS) -> dict:
    """Compare the fingerprint of the site's current data with the latest one onchain. The onchain read is cached
    briefly per tournament, in this process and in the shared chain_reads table, so repeated page loads across all
    server instances don't each cost an RPC call. Publishing clears it, and a cached read older than a version
    published here is never used."""
    digest, key = results_hash(t), chain_key(t)
    versions = published(t)
    newest_local = versions[-1].version if versions else 0
    cache_key = (network(), _cfg("STELLAR_CONTRACT_ID"), key)

    record, found = None, False
    hit = _cache().get(cache_key)
    if hit and time.monotonic() - hit[0] < max_age and _usable(hit[1], newest_local):
        record, found = hit[1], True
    if not found:
        row = _shared_read(lambda: ChainRead.query.filter_by(network=cache_key[0], contract_id=cache_key[1],
                                                        chain_key=key).first())
        if row is not None:
            age = (datetime.now(UTC) - _aware(row.read_at)).total_seconds()
            if 0 <= age < max_age and _usable(row.record, newest_local):
                record, found = row.record, True
                _cache()[cache_key] = (time.monotonic() - age, record)
    if not found:
        record = get_chain().latest(key)
        _cache()[cache_key] = (time.monotonic(), record)
        _shared_write(lambda conn: _save_read(conn, cache_key, record))
    return {"local": digest, "onchain": record, "match": bool(record) and record["hash"] == digest}


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite hands back naive datetimes


def _save_read(conn, cache_key, record):
    net, contract, key = cache_key
    rows, now = ChainRead.__table__, datetime.now(UTC)
    match = (rows.c.network == net, rows.c.contract_id == contract, rows.c.chain_key == key)
    if conn.execute(rows.update().where(*match).values(record=record, read_at=now)).rowcount == 0:
        conn.execute(rows.insert().values(network=net, contract_id=contract, chain_key=key, record=record, read_at=now))


def extend_all() -> int:
    """Keep every published version alive (not archived). Returns how many extend calls were made."""
    chain, calls = get_chain(), 0
    keys = {a.chain_key for a in Anchor.query.filter_by(network=network(), contract_id=_cfg("STELLAR_CONTRACT_ID"))}
    for key in sorted(keys):
        total = chain.versions(key)
        for start in range(1, total + 1, EXTEND_BATCH):
            chain.extend(key, start, min(start + EXTEND_BATCH - 1, total))
            calls += 1
    return calls
