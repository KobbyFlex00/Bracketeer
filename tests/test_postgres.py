"""Concurrency tests that need a real Postgres (SQLite has a single writer, so the race can't happen there).

Run with TEST_POSTGRES_URL pointing at a migrated database, e.g. CI's service container. Skipped otherwise."""
import os
import threading
import uuid

import pytest

from bracketeer import create_app, onchain
from bracketeer.engine import PairingError, generate_round
from bracketeer.extensions import db
from bracketeer.models import Game, Participant, Tournament

URL = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="set TEST_POSTGRES_URL to run the Postgres concurrency tests")


@pytest.fixture
def pg():
    url = URL.replace("postgresql://", "postgresql+psycopg://", 1) if URL.startswith("postgresql://") else URL
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": url})
    with app.app_context():
        t = Tournament(name="Race", slug=f"race-{uuid.uuid4().hex[:8]}", sport="scrabble", format="swiss",
                       status="live", settings={})
        db.session.add(t)
        for name in "ABCD":
            db.session.add(Participant(tournament=t, name=name, club="", seed_rating=1200))
        db.session.commit()
        tid = t.id
        db.session.remove()
    yield app, tid
    with app.app_context():
        db.session.execute(db.delete(Game).where(Game.tournament_id == tid))
        db.session.execute(db.delete(Participant).where(Participant.tournament_id == tid))
        db.session.execute(db.delete(Tournament).where(Tournament.id == tid))
        db.session.commit()
        db.session.remove()


def test_two_simultaneous_pairings_save_one_round(pg):
    app, tid = pg
    both_loaded = threading.Barrier(2, timeout=10)
    outcomes = []

    def request():
        with app.app_context():
            try:
                t = db.session.get(Tournament, tid)
                assert t.max_round == 0  # both requests have read "no rounds yet" before either pairs
                both_loaded.wait()
                outcomes.append(generate_round(t, "swiss"))
            except PairingError:
                db.session.rollback()
                outcomes.append("refused")
            finally:
                db.session.remove()

    threads = [threading.Thread(target=request) for _ in range(2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=30)
    assert sorted(map(str, outcomes)) == ["1", "refused"]
    with app.app_context():
        games = db.session.scalars(db.select(Game).where(Game.tournament_id == tid)).all()
        assert sorted((g.round, g.board) for g in games) == [(1, 1), (1, 2)]


def test_shared_cache_write_leaves_the_requests_own_work_uncommitted(pg):
    # The verify cache is written on its own connection: it must not commit what the request has pending.
    app, tid = pg
    with app.app_context():
        t = db.session.get(Tournament, tid)
        t.name = "Not saved"
        db.session.flush()
        onchain._forget("race-key")  # a shared-cache write
        db.session.rollback()
        db.session.remove()
        assert db.session.get(Tournament, tid).name == "Race"
        db.session.remove()
