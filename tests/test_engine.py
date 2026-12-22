import json
import random
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.engine import BAYS, FLOOR, ROOMS, TOTAL, Calendar, Plan, PlanError, check, moves, new_state

NOW = date(2027, 1, 13)


def state(**k):
    s = new_state()
    s["start"] = "2027-01-11"
    s["done"] = {b: {"day": d} for b, d in s["plan"].items() if d < 3}
    s.update(k)
    return s


def test_floor_matches_the_source_schedule():
    """83 bays, 1,134 panels, and the same panel types as the original schedule file."""
    src = json.loads((Path(__file__).parent.parent / "schedule.json").read_text())
    want = {}
    for d in src["days"]:
        for b in d["install"]["bays"]:
            want.setdefault(b["bay"], Counter()).update(b["panels"])
    assert {b: dict(c) for b, c in want.items()} == {b: v["p"] for b, v in BAYS.items()}
    assert TOTAL == 1134 and len(BAYS) == 83
    assert all(sum(v["p"].values()) == v["q"] and set(v["r"]) <= set(ROOMS) for v in BAYS.values())


def test_first_plan_obeys_all_rules():
    check(new_state(), NOW)
    assert max(FLOOR["A"].values()) == 25


def test_calendar_skips_weekends_and_days_off():
    c = Calendar("2027-01-11", ["2027-01-18"])
    assert [c.date_of(n).isoformat() for n in (1, 5, 6)] == ["2027-01-11", "2027-01-15", "2027-01-19"]
    assert c.day_of(date(2027, 1, 16)) == 6 and c.day_of(date(2026, 12, 1)) == 1
    assert Calendar("2027-01-09").date_of(1) == date(2027, 1, 11)


def random_blocks(rnd, n):
    out = []
    for i in range(n):
        d = NOW + timedelta(days=rnd.randrange(40))
        b = {"id": i, "room": rnd.choice(list(ROOMS)), "dates": [], "from": None}
        if rnd.random() < .12:
            b["from"] = d.isoformat()
        else:
            b["dates"] = [(d + timedelta(days=j)).isoformat() for j in range(rnd.randint(1, 6))]
        out.append(b)
    return out


@pytest.mark.parametrize("seed", range(8))
def test_random_blocks_limits_and_days_off(seed):
    rnd = random.Random(seed)
    for _ in range(60):
        s = state(blocks=random_blocks(rnd, rnd.randint(1, 14)))
        if rnd.random() < .5:
            s["caps"] = [rnd.randint(25, 80) for _ in range(5)]
        if rnd.random() < .4:
            s["off"] = sorted({(NOW + timedelta(days=rnd.randrange(1, 40))).isoformat() for _ in range(3)})
        # some of today's work is finished
        s["done"].update({b: {"day": 3} for b, d in s["plan"].items() if d == 3 and rnd.random() < .5})
        p = Plan(s, NOW)
        p.repair()
        z = {**s, "plan": p.a}
        check(z, NOW)
        assert all(p.a[b] == s["plan"][b] for b in s["done"])           # finished work never moves
        for b, d in p.a.items():                                        # only blocked work waits
            assert d or any(x["from"] and x["room"] in BAYS[b]["r"] for x in s["blocks"])
        again = Plan(z, NOW)
        assert again.repair() is None and not moves(p.a, again.a)       # a good plan is left alone


def test_no_change_without_reason():
    s = state()
    p = Plan(s, NOW)
    assert p.repair() is None and p.a == s["plan"]


def test_impossible_limits_are_refused():
    s = state(caps=[25] * 5)
    s["plan"] = {**s["plan"]}
    p = Plan(s, NOW)
    p.repair()
    check({**s, "plan": p.a}, NOW)


def test_next_rooms_are_near_open_and_not_blocked():
    s = state()
    s["done"].update({b: {"day": 3} for b, d in s["plan"].items() if d == 3})
    n = Plan(s, NOW).next_bays()
    assert len(n) == 4 and all(s["plan"][x["bay"]] > 3 for x in n)
    room = BAYS[n[0]["bay"]]["r"][0]
    s["blocks"] = [{"id": 1, "room": room, "dates": [NOW.isoformat()], "from": None}]
    assert n[0]["bay"] not in [x["bay"] for x in Plan(s, NOW).next_bays()]


def test_tighten_never_breaks_a_rule():
    rnd = random.Random(5)
    for _ in range(15):
        s = state(blocks=random_blocks(rnd, 3))
        p = Plan(s, NOW)
        p.repair()
        s["done"].update({b: {"day": 3} for b, d in p.a.items() if d == 3})
        for b in rnd.sample([b for b in p.a if p.a[b] > 5], 12):
            s["done"][b] = {"day": 3}
            p.a[b] = 3
        s["plan"] = dict(p.a)
        q = Plan(s, NOW)
        was = q.last()
        q.tighten()
        assert q.last() <= was
        check({**s, "plan": q.a}, NOW)
