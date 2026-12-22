"""
Scheduling engine. Pure functions: no database, no clock, no network.

Words
  bay     a group of panels that the crew installs together. A bay is never split.
  day     install day number, 1, 2, 3 ... Weekends and days off are not counted.
          Day 0 means the bay waits, because its room is blocked until released.
  today   the current install day number.

The rules that every plan must obey are in check(). Each change is checked
before it is saved. A plan that breaks a rule is never saved.
"""
import json
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

FLOOR = json.loads((Path(__file__).parent / "floor.json").read_text())
ROOMS, BAYS = FLOOR["R"], FLOOR["B"]
LEG_X = {1: 1194, 2: 803.5, 3: 415.5}
TOTAL = sum(b["q"] for b in BAYS.values())
ROOM_BAYS = defaultdict(list)
for _b, _v in BAYS.items():
    for _r in _v["r"]:
        ROOM_BAYS[_r].append(_b)


class PlanError(Exception):
    """A change that is not possible. The text is shown to the user."""


# ---------------------------------------------------------------- calendar
# Without a start date the app counts days: Day 1, Day 2 ... Inside, these days are
# dates in the year 2000, so that every rule works the same with and without a date.
NO_DATE = "2000-01-03"
NOT_STARTED = date(1999, 12, 31)


class Calendar:
    """Turns day numbers into dates. Monday to Friday, without the days off."""

    def __init__(self, start: str | None, off=()):
        self.start = date.fromisoformat(start or NO_DATE)
        self.off = {date.fromisoformat(d) for d in off} if start else set()
        self._days: list[date] = []

    def works(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.off

    def date_of(self, n: int) -> date | None:
        if n < 1:
            return None
        while len(self._days) < n:
            d = self._days[-1] + timedelta(days=1) if self._days else self.start
            while not self.works(d):
                d += timedelta(days=1)
            self._days.append(d)
        return self._days[n - 1]

    def day_of(self, d: date) -> int:
        """Number of the first install day on or after this date."""
        n = 1
        while self.date_of(n) < d:
            n += 1
        return n


# ---------------------------------------------------------------- plan
def new_state() -> dict:
    return {"plan": dict(FLOOR["A"]), "caps": [42, 42, 56, 56, 65], "start": None,
            "off": [], "blocks": [], "done": {}, "pulled": {}, "next_id": 1}


class Plan:
    """A plan together with the blocks, the limits and the calendar."""

    def __init__(self, state: dict, now: date):
        self.s = state
        self.a = dict(state["plan"])
        self.cal = Calendar(state["start"], state["off"])
        self.today = self.cal.day_of(now)
        # Before the start date, day 1 can still change like every other day.
        self.started = now >= self.cal.date_of(1)
        self.open_from = self.today + 1 if self.started else self.today
        self._bad: dict[tuple, bool] = {}

    # facts -------------------------------------------------------------
    def done(self, b):
        return b in self.s["done"]

    def on(self, d):
        return [b for b, x in self.a.items() if x == d]

    def last(self):
        return max(self.a.values())

    def cap(self, d):
        return self.s["caps"][min(4, (d - 1) // 5)]

    def over_ok(self, b):
        """Extra work that the crew took because it finished early."""
        p = self.s["pulled"].get(b)
        return bool(p and p["day"] == self.a[b])

    def load(self, d):
        return sum(BAYS[b]["q"] for b in self.on(d) if not self.over_ok(b))

    def blocked(self, room, d):
        iso = self.cal.date_of(d)
        if iso is None:
            return False
        iso = iso.isoformat()
        return any(x["room"] == room and (iso in x["dates"] or (x["from"] and iso >= x["from"]))
                   for x in self.s["blocks"])

    def bad(self, b, d):
        k = (b, d)
        if k not in self._bad:
            self._bad[k] = any(self.blocked(r, d) for r in BAYS[b]["r"])
        return self._bad[k]

    def crowded(self, d):
        """The day is over its limit and still has work that can move."""
        return self.load(d) > self.cap(d) and any(
            not self.done(b) and not self.over_ok(b) for b in self.on(d))

    # candidates ----------------------------------------------------------
    def places(self, b, today_too=False, per_day=4):
        """Every allowed new day for bay b, alone or as a swap. Best first."""
        d, q = self.a[b], BAYS[b]["q"]
        here = self.on(d) if d else []
        rest = [x for x in here if x != b]
        w_here, w_rest, end, out = walk(here), walk(rest), self.last() + 1, []
        lo = self.today if today_too else self.open_from
        e = lo
        while e <= end or (not out and e <= end + 260):
            if e != d and not self.bad(b, e):
                there = self.on(e)
                w_there, load = walk(there), self.load(e)
                near = per_day * (abs(e - d) if d else e - self.today)
                if load + q <= self.cap(e):
                    cost = (walk(there + [b]) - w_there + w_rest - w_here + 70 + near
                            + (3 * q if d else 0) + (0 if there else 150))
                    out.append((cost, b, d, e, None))
                if d:
                    room = self.cap(d) - self.load(d) + q
                    for u in there:
                        uq = BAYS[u]["q"]
                        if (self.done(u) or self.over_ok(u) or uq > room or self.bad(u, d)
                                or load - uq + q > self.cap(e)):
                            continue
                        cost = (walk([x for x in there if x != u] + [b]) - w_there
                                + walk(rest + [u]) - w_here + 90 + near + 3 * max(0, q - uq))
                        out.append((cost, b, d, e, u))
            e += 1
        return sorted(out, key=lambda c: (c[0], c[3], c[4] or ""))

    def waits(self, b):
        """Bay b has no possible day. It waits, and other work can fill its day."""
        d, q = self.a[b], BAYS[b]["q"]
        here = self.on(d)
        rest = [x for x in here if x != b]
        out = [(400, b, d, 0, None)]
        for e in range(max(d + 1, self.open_from), self.last() + 1):
            for u in self.on(e):
                if (not self.done(u) and not self.over_ok(u) and not self.bad(u, d)
                        and self.load(d) - q + BAYS[u]["q"] <= self.cap(d)):
                    out.append((walk(rest + [u]) - walk(here) + 4 * (e - d)
                                + 3 * max(0, q - BAYS[u]["q"]), b, d, 0, u))
        return sorted(out, key=lambda c: (c[0], c[4] or ""))

    def apply(self, c):
        _, b, d, e, u = c
        self.a[b] = e
        if u:
            self.a[u] = d

    # repair --------------------------------------------------------------
    def repair(self, pick: int = 0):
        """
        Move work until every rule is obeyed. Changes as little as possible.
        `pick` selects the alternative for the first change. Returns that first
        change, or None when nothing had to change.
        """
        first = None
        for step in range(400):
            stuck = sorted((b for b in self.a if not self.done(b) and self.a[b] >= self.today
                            and self.bad(b, self.a[b])), key=lambda b: (self.a[b], b))
            if stuck:
                c = self.places(stuck[0]) or self.waits(stuck[0])
                if step == 0:                      # one alternative for each replacement
                    seen, uniq = set(), []
                    for x in c:
                        if x[4] not in seen:
                            seen.add(x[4])
                            uniq.append(x)
                    if pick >= len(uniq):
                        return False
                    c = uniq[pick:]
                c = c[0]
            else:
                ready = next(((b, p) for b in sorted(self.on(0)) if (p := self.places(b))), None)
                if ready:
                    c = ready[1][0]
                else:
                    d = next((x for x in range(self.today, self.last() + 1) if self.crowded(x)), None)
                    if d is None:
                        return first
                    opts = []
                    for b in self.on(d):
                        if self.done(b) or self.over_ok(b):
                            continue
                        opts += [x for x in self.places(b)
                                 if not x[4] or BAYS[x[4]]["q"] < BAYS[b]["q"]][:1]
                    if not opts:
                        raise PlanError("These limits do not work. No day has enough room.")
                    c = min(opts, key=lambda x: (x[0], x[1]))
            first = first or c
            self.apply(c)
        raise PlanError("The system found no plan that obeys all rules. Nothing was changed.")

    # finished early --------------------------------------------------------
    def next_bays(self, n=4):
        """Work from later days that is near today's rooms and is not blocked today."""
        now = [b for b in self.on(self.today)]
        here = set(r for b in now for r in BAYS[b]["r"])
        base, room, out = walk(now), self.cap(self.today) - self.load(self.today), []
        for b in self.a:
            if self.done(b) or 0 < self.a[b] <= self.today or self.bad(b, self.today):
                continue
            q = BAYS[b]["q"]
            cost = walk(now + [b]) - base
            if now:
                cost += 0.3 * min(walk([x, b]) for x in now)
            if here & set(BAYS[b]["r"]):
                cost -= 45                          # the crew is in this room already
            over = max(0, q - room)
            out.append((cost + (120 if over else 0) - self.a[b], b, over))
        return [{"bay": b, "from": self.a[b], "over": over} for _, b, over in sorted(out)[:n]]

    def tighten(self):
        """Move the work of the last day into earlier days, as long as all of it fits."""
        while self.last() > self.open_from:
            end, keep = self.last(), dict(self.a)
            for b in sorted(self.on(end), key=lambda x: -BAYS[x]["q"]):
                if self.done(b):
                    break
                p = [c for c in self.places(b) if c[3] < end and not c[4]]
                if not p:
                    break
                self.apply(p[0])
            if self.on(end):
                self.a = keep
                return


def walk(bays) -> float:
    """Length of corridor that the crew uses on one day, in map units."""
    if len(bays) < 2:
        return 0
    xs, dep, main = [], defaultdict(list), False
    for b in bays:
        kind, leg, v = BAYS[b]["l"]
        if kind == "M":
            xs.append(v)
            main = True
        else:
            xs.append(LEG_X[leg])
            dep[kind, leg].append(v)
    if not main and len(dep) == 1:
        v = next(iter(dep.values()))
        return max(v) - min(v)
    return max(xs) - min(xs) + sum(max(v) for v in dep.values())


def check(state: dict, now: date) -> None:
    """Raise an error if the plan breaks a rule. Runs before every save."""
    p = Plan(state, now)
    def rule(ok, text):
        if not ok:
            raise AssertionError(text)
    rule(set(p.a) == set(BAYS), "a bay is missing")
    rule(all(isinstance(d, int) and d >= 0 for d in p.a.values()), "wrong day number")
    rule(len(state["caps"]) == 5 and all(25 <= c <= 200 for c in state["caps"]), "wrong limits")
    rule(set(state["done"]) <= set(BAYS), "unknown finished bay")
    rule(all(1 <= p.a[b] <= p.today for b in state["done"]), "finished work on a wrong day")
    rule(all(x["room"] in ROOMS for x in state["blocks"]), "unknown blocked room")
    for d in range(p.today, p.last() + 1):
        rule(not p.crowded(d), f"day {d} is over its limit")
    for b, d in p.a.items():
        if d >= p.today and not p.done(b):
            rule(not p.bad(b, d), f"bay {b} is on a blocked day")


def moves(a: dict, z: dict) -> list[dict]:
    return [{"bay": b, "from": a[b], "to": z[b]} for b in a if a[b] != z[b]]


def panels(bays) -> dict:
    t = defaultdict(int)
    for b in bays:
        for k, v in BAYS[b]["p"].items():
            t[k] += v
    return dict(t)
