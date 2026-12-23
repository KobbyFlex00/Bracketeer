import io
import json
import urllib.error

import pytest

from bracketeer import woogles
from bracketeer.models import Player, Tournament

SAMPLE = {"json": json.dumps({"Data": {
    "CSW24.classic.regular": {"r": 1734.6, "rd": 61.2, "v": 0.06, "ts": 1},
    "NWL23.classic.blitz": {"r": 1500, "rd": 350, "v": 0.06, "ts": 2},
}})}


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_parse_reads_each_pool():
    assert woogles.parse(SAMPLE) == {"CSW24.classic.regular": {"r": 1735, "rd": 61},
                                     "NWL23.classic.blitz": {"r": 1500, "rd": 350}}
    assert woogles.parse({"json": ""}) == {}


def test_fetch_posts_the_username():
    seen = {}

    def opener(req, timeout):
        seen.update(url=req.full_url, body=json.loads(req.data), method=req.get_method())
        return _Resp(json.dumps(SAMPLE).encode())

    assert woogles.fetch("kofim", opener=opener)["CSW24.classic.regular"]["r"] == 1735
    assert seen == {"url": woogles.RATINGS_URL, "body": {"username": "kofim"}, "method": "POST"}


@pytest.mark.parametrize("exc,msg", [
    (urllib.error.HTTPError(woogles.RATINGS_URL, 404, "nf", {}, None), "no Woogles user"),
    # what Woogles really sends for an unknown username
    (urllib.error.HTTPError(woogles.RATINGS_URL, 400, "bad", {},
                            io.BytesIO(b'{"code":"invalid_argument","message":"user not found"}')), "no Woogles user"),
    (urllib.error.HTTPError(woogles.RATINGS_URL, 500, "err", {}, io.BytesIO(b"oops")), "answered 500"),
    (urllib.error.URLError("down"), "didn't answer"),
])
def test_fetch_errors_are_readable(exc, msg):
    def opener(req, timeout):
        raise exc
    with pytest.raises(woogles.WooglesError, match=msg):
        woogles.fetch("x", opener=opener)


@pytest.mark.parametrize("raw,clean", [("kofim", "kofim"), ("@kofim", "kofim"), ("https://woogles.io/profile/kofim/", "kofim"),
                                       ("", None), ("  ", None)])
def test_clean_username(raw, clean):
    assert woogles.clean_username(raw) == clean


def test_clean_username_rejects_junk():
    with pytest.raises(ValueError):
        woogles.clean_username("kofi mensah")


def _create(admin, names):
    admin.post("/admin/tournaments", data={"sport": "scrabble", "name": "Xmas Bash", "format": "swiss"})
    t = Tournament.query.order_by(Tournament.id.desc()).first()
    admin.post(f"/admin/t/{t.id}/participants/bulk", data={"lines": "\n".join(names)})
    return t


def test_usernames_from_bulk_add_and_fetch(admin, monkeypatch):
    t = _create(admin, ["Kofi Mensah, ATU, , kofim", "Ama Owusu, UG", "Yaw Boateng, ATU, 1300, @ghost"])
    by_name = {p.name: p.player for p in t.participants}
    assert by_name["KOFI MENSAH"].woogles_username == "kofim"
    assert by_name["AMA OWUSU"].woogles_username is None

    def fake(username):
        if username == "ghost":
            raise woogles.WooglesError("no Woogles user “ghost”")
        return woogles.parse(SAMPLE)
    monkeypatch.setattr(woogles, "fetch", fake)
    resp = admin.post(f"/admin/t/{t.id}/woogles", follow_redirects=True)
    assert b"Fetched Woogles ratings for 1 player" in resp.data
    assert b"ghost" in resp.data  # the failure is listed, the others still saved
    assert by_name["KOFI MENSAH"].woogles_ratings["CSW24.classic.regular"]["r"] == 1735
    page = admin.get(f"/admin/t/{t.id}?tab=participants").data
    assert b"1735" in page and b"Fetch Woogles ratings" in page


def test_username_carries_to_the_next_tournament(admin):
    _create(admin, ["Kofi Mensah, ATU, , kofim"])
    t2 = _create(admin, ["Kofi Mensah, ATU"])
    assert t2.participants[0].player.woogles_username == "kofim"


def test_changing_the_username_drops_old_ratings(admin):
    t = _create(admin, ["Kofi Mensah, ATU, , kofim"])
    p = t.participants[0]
    p.player.woogles_ratings = woogles.parse(SAMPLE)
    admin.post(f"/admin/t/{t.id}/participants/{p.id}",
               data={"action": "edit", "name": p.name, "club": p.club, "rating": p.seed_rating, "woogles": "kofi2"})
    assert p.player.woogles_username == "kofi2" and p.player.woogles_ratings is None


def test_fetch_without_usernames_says_so(admin):
    t = _create(admin, ["Ama Owusu, UG"])
    assert b"Add Woogles usernames first" in admin.post(f"/admin/t/{t.id}/woogles", follow_redirects=True).data


def test_pool_setting_is_validated(admin):
    t = _create(admin, ["Ama Owusu, UG"])
    base = {"name": t.name, "format": t.format, "status": t.status}
    admin.post(f"/admin/t/{t.id}/settings", data={**base, "woogles_pool": "NWL23.classic.rapid"})
    assert t.setting("woogles_pool") == "NWL23.classic.rapid"
    resp = admin.post(f"/admin/t/{t.id}/settings", data={**base, "woogles_pool": "fifteen plus one"}, follow_redirects=True)
    assert b"CSW24.classic.regular" in resp.data and t.setting("woogles_pool") == "NWL23.classic.rapid"


def test_merge_keeps_the_username(db):
    a, b = Player(sport="scrabble", name="A", woogles_username="kofim"), Player(sport="scrabble", name="B")
    db.session.add_all([a, b])
    db.session.commit()
    from bracketeer.players import merge
    merge(a, b)
    assert b.woogles_username == "kofim"


@pytest.mark.parametrize("body", [[], {"other": 1}, {"json": "[1, 2]"}, {"json": '{"Data": [1]}'}, {"json": "not json"}])
def test_parse_rejects_odd_answers(body):
    with pytest.raises(ValueError):
        woogles.parse(body)


def test_unrated_player_is_empty_not_an_error():
    assert woogles.parse({"json": "{}"}) == {} and woogles.parse({"json": '{"Data": {}}'}) == {}


def test_one_surprise_does_not_lose_the_others():
    a, b = Player(name="A", woogles_username="a"), Player(name="B", woogles_username="b")

    def fetcher(u):
        if u == "a":
            raise RuntimeError("boom")
        return {"CSW24.classic.regular": {"r": 1600, "rd": 70}}
    updated, errors = woogles.refresh([a, b], fetcher)
    assert updated == 1 and b.woogles_ratings and errors == ["A: unexpected error"]


def test_slow_answers_are_cut_off(monkeypatch):
    import threading
    monkeypatch.setattr(woogles, "BUDGET", 0.2)
    gate = threading.Event()
    a, b = Player(name="A", woogles_username="a"), Player(name="B", woogles_username="b")

    def fetcher(u):
        if u == "a":
            gate.wait(5)
        return {"CSW24.classic.regular": {"r": 1600, "rd": 70}}
    updated, errors = woogles.refresh([a, b], fetcher)
    gate.set()
    assert updated == 1 and b.woogles_ratings and "too slow" in errors[0]


def test_rename_into_another_profile_keeps_its_username(admin):
    _create(admin, ["Kofi Mensah, ATU, , kofim"])
    t = _create(admin, ["K Mensah, ATU, , kofi_old"])
    p = t.participants[0]
    old = p.player
    admin.post(f"/admin/t/{t.id}/participants/{p.id}",
               data={"action": "edit", "name": "Kofi Mensah", "club": "ATU", "rating": p.seed_rating, "woogles": "kofi_old"})
    assert p.player is not old and p.player.woogles_username == "kofim"


def test_backup_keeps_the_username(admin, db):
    from bracketeer.backup import export_tournament, import_data
    t = _create(admin, ["Kofi Mensah, ATU, , kofim"])
    data = export_tournament(t)
    assert data["participants"][0]["woogles"] == "kofim"
    for p in list(t.participants):
        p.player.woogles_username = None
    db.session.commit()
    t2 = import_data(data)
    assert t2.participants[0].player.woogles_username == "kofim"


def test_merge_same_username_keeps_the_fresher_ratings(db):
    from datetime import UTC, datetime, timedelta

    from bracketeer.players import merge
    now = datetime.now(UTC)
    a = Player(sport="scrabble", name="A", woogles_username="k", woogles_ratings={"x": {"r": 2, "rd": 1}},
               woogles_fetched_at=now)
    b = Player(sport="scrabble", name="B", woogles_username="k", woogles_ratings={"x": {"r": 1, "rd": 1}},
               woogles_fetched_at=now - timedelta(days=1))
    db.session.add_all([a, b])
    db.session.commit()
    merge(a, b)
    assert b.woogles_ratings["x"]["r"] == 2


def _fetched(admin, monkeypatch):
    monkeypatch.setattr(woogles, "fetch", lambda u: {"CSW24.classic.regular": {"r": 1750, "rd": 60}})
    t = _create(admin, ["Kofi Mensah, ATU, , kofim", "Ama Owusu, ATU"])
    admin.post(f"/admin/t/{t.id}/woogles")
    return t


def test_public_standings_show_woogles(admin, client, monkeypatch):
    t = _fetched(admin, monkeypatch)
    page = client.get(f"/t/{t.slug}").get_data(as_text=True)
    assert '<td class="num hide-sm muted">1750</td>' in page and "&#39;rd&#39;" not in page
    lines = client.get(f"/t/{t.slug}/standings.csv").get_data(as_text=True).splitlines()
    assert lines[0].endswith("Woogles")
    assert {line.rsplit(",", 1)[1] for line in lines[1:]} == {"1750", ""}


def test_bad_stored_pool_falls_back(admin, client, monkeypatch, db):
    t = _fetched(admin, monkeypatch)
    t.settings = {**(t.settings or {}), "woogles_pool": ["not", "a", "pool"]}
    db.session.commit()
    assert "1750" in client.get(f"/t/{t.slug}").get_data(as_text=True)


def test_display_settings_do_not_change_the_fingerprint(admin, monkeypatch, db):
    from bracketeer.onchain import canonical_results
    t = _fetched(admin, monkeypatch)
    before = canonical_results(t)
    t.settings = {**(t.settings or {}), "woogles_public": False, "woogles_pool": "NWL23.classic.blitz"}
    db.session.commit()
    assert canonical_results(t) == before


def test_public_standings_hide_woogles_when_switched_off(admin, client, monkeypatch, db):
    t = _fetched(admin, monkeypatch)
    t.settings = {**(t.settings or {}), "woogles_public": False}
    db.session.commit()
    assert "1750" not in client.get(f"/t/{t.slug}").get_data(as_text=True)
    assert "Woogles" not in client.get(f"/t/{t.slug}/standings.csv").get_data(as_text=True)


def test_no_woogles_column_without_ratings(admin, client):
    t = _create(admin, ["Kofi Mensah, ATU, , kofim"])
    assert "Woogles" not in client.get(f"/t/{t.slug}").get_data(as_text=True)
