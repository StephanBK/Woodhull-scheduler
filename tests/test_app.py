import json
import random
import threading
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app import store
from app.db import engine
from app.engine import BAYS, ROOMS, Plan, check


def today_bays(p):
    return [b for b, d in p["plan"].items() if d == p["today"]]


def valid():
    rev, s = store.read()
    check(s, store.site_day(s))
    return rev, s


def test_links_and_roles(client, do, plan):
    assert client.get("/api/plan").status_code == 401
    assert client.get("/api/plan", headers={"X-Key": "wrong"}).status_code == 401
    assert client.get("/api/floor", headers={"X-Key": client.k["hospital"]}).status_code == 200
    assert "keys" not in plan("hospital") and "log" not in plan("hospital") and "keys" not in plan("installer")
    do("hospital", "limits", 403, caps=[50] * 5)
    do("hospital", "done", 403, bay="15")
    do("installer", "undo", 403)
    do("installer", "release", 403, id=1)
    assert client.get("/api/export", headers={"X-Key": client.k["installer"]}).status_code == 403
    old = client.k["hospital"]
    assert client.post("/api/link/hospital", headers={"X-Key": client.k["inovues"]}).status_code == 200
    assert client.get("/api/plan", headers={"X-Key": old}).status_code == 401
    for path in ("/hospital/x", "/installer/x", "/inovues/x", "/sw.js", "/app.js", "/"):
        assert client.get(path).status_code == 200
    assert client.get("/admin/x").status_code == 404


def test_block_with_alternatives(client, do, plan):
    p = plan("hospital")
    bay = today_bays(p)[0]
    room = BAYS[bay]["r"][0]
    o = client.post("/api/options", headers={"X-Key": client.k["hospital"]},
                    json={"room": room, "dates": [p["date"]]}).json()
    assert len(o) == 3 and len({x["id"] for x in o}) == 3
    z = do("hospital", "block", room=room, dates=[p["date"]], option=o[1]["id"])
    for m in o[1]["moves"]:
        assert z["plan"][m["bay"]] == m["to"]
    assert z["plan"][bay] != p["today"]
    valid()
    do("hospital", "block", 409, room=room, dates=[p["date"]])          # blocked already
    z = do("hospital", "release", id=z["blocks"][0]["id"])
    assert not z["blocks"]
    do("hospital", "release", 409, id=1)


def test_block_until_released_waits_and_comes_back(do):
    z = do("hospital", "block", room="RM-66", frm="2027-01-13")
    w = [b for b, d in z["plan"].items() if d == 0]
    assert w and all("RM-66" in BAYS[b]["r"] for b in w)
    z = do("hospital", "release", id=z["blocks"][0]["id"])
    assert 0 not in z["plan"].values()
    valid()


@pytest.mark.parametrize("args", [
    {"room": "RM-999", "dates": ["2027-01-14"]}, {"room": "RM-23", "dates": ["2027-01-01"]},
    {"room": "RM-23", "dates": ["nonsense"]}, {"room": "RM-23", "dates": []}, {"room": "RM-23", "dates": [5]},
    {"room": None, "dates": ["2027-01-14"]}, {"room": "RM-23", "dates": ["2040-01-14"]}, {"room": "RM-16", "dates": ["2027-01-14"]}])
def test_wrong_input_changes_nothing(do, args):
    a = valid()
    do("hospital", "block", 409, **args)
    assert valid() == a


def test_same_request_twice_counts_once(do):
    r = uuid.uuid4().hex
    a = do("hospital", "block", rid=r, room="RM-23", dates=["2027-01-13"])
    b = do("hospital", "block", rid=r, room="RM-23", dates=["2027-01-13"])
    assert a["revision"] == b["revision"] == b["saved"] and len(b["blocks"]) == 1


def test_finished_and_not_finished(do, plan):
    p = plan("installer")
    b = today_bays(p)[0]
    assert b in do("installer", "done", bay=b)["done"]
    assert do("installer", "done", bay=b)["revision"] == p["revision"] + 1        # twice is harmless
    assert b not in do("installer", "undone", bay=b)["done"]
    later = next(x for x, d in p["plan"].items() if d == 9)
    do("installer", "done", 409, bay=later)
    do("installer", "done", 409, bay="nope")


def test_finished_early_next_rooms(do, plan):
    p = plan("installer")
    for b in today_bays(p):
        p = do("installer", "done", bay=b)
    assert p["next"]
    for _ in range(6):                                   # keep working far above the limit
        n = p["next"][0]
        p = do("installer", "pull", bay=n["bay"])
        assert p["plan"][n["bay"]] == p["today"] and n["bay"] in p["pulled"]
        p = do("installer", "done", bay=n["bay"])
        valid()
    n = p["next"][0]["bay"]
    was = p["plan"][n]
    do("installer", "pull", bay=n)
    p = do("installer", "putback", bay=n)
    assert p["plan"][n] == was and n not in p["pulled"]
    valid()


def test_hospital_blocks_extra_room(do, plan):
    p = plan("installer")
    n = p["next"][0]["bay"]
    do("installer", "pull", bay=n)
    p = do("hospital", "block", room=BAYS[n]["r"][0], dates=[p["date"]])
    assert p["plan"][n] != p["today"] and n not in p["pulled"]
    valid()


def test_work_left_over_from_yesterday(do, plan):
    b = today_bays(plan())
    p = do("inovues", "pretend", date="2027-01-14")
    assert set(p["open"]) == set(b)
    p = do("installer", "done", bay=b[0])                # it was finished, only not marked
    assert p["plan"][b[0]] == 3 and p["open"] == b[1:]
    p = do("installer", "carry", bay=b[1])
    assert p["plan"][b[1]] >= 4 and not p["open"]
    do("installer", "carry", 409, bay=b[1])
    valid()


def test_limits_start_and_days_off(do):
    p = do("inovues", "limits", caps=[42, 42, 44, 56, 65])
    assert all(sum(BAYS[b]["q"] for b, x in p["plan"].items() if x == d) <= 44 for d in range(11, 16))
    do("inovues", "limits", 409, caps=[1, 2, 3, 4, 5])
    do("inovues", "limits", 409, caps=["a"] * 5)
    do("inovues", "limits", 409, caps=None)
    do("inovues", "start", 409, date="2027-02-01")       # work is finished already
    d18 = p["dates"].index("2027-01-18")
    p = do("inovues", "dayoff", date="2027-01-18", off=True)
    assert p["dates"][d18] == "2027-01-19"
    do("inovues", "dayoff", 409, date="2027-01-16", off=True)
    do("inovues", "dayoff", 409, date="2027-01-12", off=True)
    p = do("inovues", "dayoff", date="2027-01-18", off=False)
    assert p["dates"][d18] == "2027-01-18"
    valid()


def test_undo_keeps_finished_work(do, plan):
    a = plan()
    do("hospital", "block", room="RM-23", dates=["2027-01-13"])
    do("inovues", "limits", caps=[42, 42, 50, 56, 65])
    b = next(x for x in today_bays(plan()))
    do("installer", "done", bay=b)
    p = do("inovues", "undo")
    assert p["caps"] == a["caps"] and len(p["blocks"]) == 1 and b in p["done"]
    p = do("inovues", "undo")
    assert not p["blocks"] and b in p["done"]
    assert {k: v for k, v in p["plan"].items() if k != b} == {k: v for k, v in a["plan"].items() if k != b} or valid()
    do("inovues", "undo", 409)
    p = do("inovues", "restore", revision=2)
    assert len(p["blocks"]) == 1
    do("inovues", "restore", 409, revision=999)
    valid()


def test_many_people_at_the_same_time(client, do):
    """24 people save at the same moment. No change is lost and the plan stays correct."""
    rooms = [r for r in ROOMS if r.startswith("RM") and r not in ("RM-14", "RM-15", "RM-16", "RM-17")][:24]
    start, res = threading.Barrier(24), []

    def go(r):
        start.wait()
        x = client.post("/api/change", headers={"X-Key": client.k["hospital"]}, json={
            "op": "block", "args": {"room": r, "dates": ["2027-01-20"]}, "request_id": uuid.uuid4().hex})
        while x.status_code in (409, 503):               # what the app does: send it again
            x = client.post("/api/change", headers={"X-Key": client.k["hospital"]}, json={
                "op": "block", "args": {"room": r, "dates": ["2027-01-20"]}, "request_id": uuid.uuid4().hex})
        res.append(x.status_code)
    t = [threading.Thread(target=go, args=(r,)) for r in rooms]
    [x.start() for x in t]
    [x.join() for x in t]
    rev, s = valid()
    assert res == [200] * 24 and {b["room"] for b in s["blocks"]} == set(rooms) and rev == 25


def test_database_failure_changes_nothing(client, do, monkeypatch):
    before = valid()
    import app.store as st
    real = st.check

    def boom(*a):
        raise AssertionError("simulated")
    monkeypatch.setattr(st, "check", boom)
    do("hospital", "block", 500, room="RM-23", dates=["2027-01-13"])
    monkeypatch.setattr(st, "check", real)
    assert valid() == before


@pytest.mark.parametrize("seed", range(12))
def test_random_project_with_dates(do, plan, seed):
    play(do, plan, seed)


@pytest.mark.days
@pytest.mark.parametrize("seed", range(12))
def test_random_project_with_day_numbers(do, plan, seed):
    play(do, plan, seed)


def play(do, plan, seed):
    """Play the full project with random events. Every saved plan must be correct."""
    rnd, p = random.Random(seed), plan()
    d = date.fromisoformat(p["date"])
    for _ in range(90):
        if len(p["done"]) == len(BAYS):
            break
        for _ in range(rnd.randint(0, 2)):
            free = [r for r in ROOMS if any(b not in p["done"] for b in BAYS if r in BAYS[b]["r"])]
            r = rnd.choice(free)
            day = (d + timedelta(days=rnd.randrange(6))).isoformat()
            if not any(b["room"] == r for b in p["blocks"]):
                p = do("hospital", "block", room=r, **({"frm": day} if rnd.random() < .15 else {"dates": [day]}))
        if p["blocks"] and rnd.random() < .5:
            p = do("hospital", "release", id=rnd.choice(p["blocks"])["id"])
        p = plan()
        if rnd.random() < .1:
            p = do("inovues", "undo") if any(x["kind"] == "plan" and not x["undone"] for x in p["log"]) else p
        p = plan()
        for b in p["open"]:
            p = do("installer", rnd.choice(["done", "carry"]), bay=b)
        if p["workday"]:
            for b in today_bays(p):
                if b not in p["done"] and rnd.random() < .93:
                    p = do("installer", "done", bay=b)
            if p["next"] and rnd.random() < .3:
                b = p["next"][0]["bay"]
                do("installer", "pull", bay=b)
                p = do("installer", "done", bay=b)
        valid()
        d += timedelta(days=1)
        p = do("inovues", "pretend", date=d.isoformat())
        if d.day % 9 == 0:
            for b in [x for x in p["blocks"] if x["from"]]:
                p = do("hospital", "release", id=b["id"])
    assert len(p["done"]) == len(BAYS), (d, len(p["done"]))


def test_export_and_health(client, do):
    do("hospital", "block", room="RM-23", dates=["2027-01-13"])
    e = client.get("/api/export", headers={"X-Key": client.k["inovues"]}).json()
    assert e["revision"] == 2 and len(e["changes"]) == 2 and e["state"]["blocks"]
    assert client.get("/api/health").json() == {"status": "ok", "revision": 2}


def test_unchanged_plan_is_not_sent_again(client, do):
    h = {"X-Key": client.k["hospital"]}
    t = client.get("/api/plan", headers=h).headers["etag"]
    assert client.get("/api/plan", headers={**h, "If-None-Match": t}).status_code == 304
    do("hospital", "block", room="RM-23", dates=["2027-01-13"])
    assert client.get("/api/plan", headers={**h, "If-None-Match": t}).status_code == 200


def test_restart_keeps_everything(client, do):
    do("hospital", "block", room="RM-23", dates=["2027-01-13"])
    a, k = valid(), store.keys()
    store.init()
    assert valid() == a and store.keys() == k


@pytest.mark.days
def test_day_numbers_work_like_dates(client, do, plan):
    p = plan("hospital")
    assert p["start"] is None and p["today"] == 3 and p["started"]
    d5 = p["dates"][4]
    room = BAYS[next(b for b, d in p["plan"].items() if d == 5)]["r"][0]
    o = client.post("/api/options", headers={"X-Key": client.k["hospital"]}, json={"room": room, "dates": [d5]}).json()
    assert len(o) == 3
    do("hospital", "block", room=room, dates=[d5], option=o[0]["id"])
    assert "Day 5" in plan()["log"][0]["note"]
    do("inovues", "dayoff", 409, date="2027-01-18", off=True)
    valid()


@pytest.mark.days
def test_start_date_turns_days_into_dates_and_back(do, plan):
    do("inovues", "reset")
    # before the first finished work
    rev, s = store.read()
    for b in list(s["done"]):
        do("inovues", "undone", bay=b)
    p = do("inovues", "pretend", date="1999-12-31")
    assert not p["started"] and p["today"] == 1
    days = [p["dates"][i] for i in (3, 5, 9)]
    p = do("hospital", "block", room="RM-23", dates=days)
    p = do("hospital", "block", room="RM-66", frm=p["dates"][7])
    before = p["plan"]
    p = do("inovues", "start", date="2027-03-01")
    want = [p["dates"][i] for i in (3, 5, 9)]
    assert want == ["2027-03-04", "2027-03-08", "2027-03-12"]
    assert p["blocks"][0]["dates"] == want and p["blocks"][1]["from"] == p["dates"][7]
    assert p["plan"] == before and not p["started"]
    p = do("inovues", "undo")
    assert p["start"] is None and p["blocks"][0]["dates"] == days
    p = do("inovues", "start", date="2027-03-01")
    p = do("inovues", "start", date="2027-03-08")                    # moved: real dates stay
    assert p["blocks"][0]["dates"] == want
    p = do("inovues", "start", date=None)                            # days again
    assert p["start"] is None and p["blocks"][0]["dates"] == [p["dates"][i] for i in (0, 4)]
    valid()


@pytest.mark.days
def test_restore_a_day_plan_after_the_date_is_fixed(do, plan):
    p = plan()
    for b in list(p["done"]):
        do("inovues", "undone", bay=b)
    do("inovues", "pretend", date="1999-12-31")
    p = do("hospital", "block", room="RM-66", dates=[p["dates"][9]])
    r = p["saved"]
    p = do("inovues", "start", date="2027-03-01")
    p = do("inovues", "pretend", date="2027-03-01")
    do("installer", "done", bay=today_bays(p)[0])
    do("hospital", "release", id=p["blocks"][0]["id"])
    p = do("inovues", "restore", revision=r)
    assert p["start"] == "2027-03-01" and p["blocks"][0]["dates"] == ["2027-03-12"]
    valid()


@pytest.mark.days
def test_showcase_and_reset(client, do, plan):
    k = store.keys()["showcase"]
    j = client.get("/api/showcase", headers={"X-Key": k}).json()
    assert set(j) == set(store.ROLES)
    assert client.get("/api/plan", headers={"X-Key": k}).status_code == 401
    assert client.get("/api/showcase", headers={"X-Key": client.k["hospital"]}).status_code == 401
    assert "showcase" not in plan()["keys"]
    first = plan()
    do("hospital", "block", room="RM-23", dates=[first["date"]])
    p = do("hospital", "reset")
    assert p["plan"] == first["plan"] and not p["blocks"] and set(p["done"]) == set(first["done"])
    do("inovues", "undo", 409)


def test_live_app_has_no_test_functions(client, do, monkeypatch):
    k = store.keys()["showcase"]
    monkeypatch.setattr(store, "TEST_COPY", False)
    do("inovues", "reset", 409)
    do("inovues", "pretend", 409, date="2027-01-20")
    assert client.get("/showcase/x").status_code == 404
    assert client.get("/api/showcase", headers={"X-Key": k}).status_code == 401
