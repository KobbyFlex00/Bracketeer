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
