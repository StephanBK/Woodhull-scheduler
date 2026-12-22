"""
Saving the plan.

How a change is saved
  1. Read the plan and its revision number.
  2. Calculate the new plan and check every rule (engine.check).
  3. Save it only if the revision number is still the same. If someone else
     saved in the meantime, start again from step 1 with the newer plan.
Steps 2 and 3 run in one database transaction: all of it is saved, or nothing.

Every request has an id. If a phone sends the same request twice because the
connection dropped, the second one changes nothing.
"""
import copy
import json
import os
import secrets
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import backup
from app.db import engine as db
from app.engine import (BAYS, NOT_STARTED, ROOM_BAYS, ROOMS, TOTAL, Calendar, Plan, PlanError,
                        check, moves, new_state, panels)

SITE = ZoneInfo("America/New_York")
TEST_COPY = os.environ.get("TEST_COPY") == "1"
ROLES = ("hospital", "installer", "inovues")


class Conflict(PlanError):
    """The plan changed while the user looked at it."""


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def site_day(state: dict) -> date:
    """Today in the plan. The test copy can pretend another day."""
    if TEST_COPY and state.get("pretend"):
        return date.fromisoformat(state["pretend"])
    return real_day() if state["start"] else NOT_STARTED


def real_day() -> date:
    return datetime.now(SITE).date()


def move_calendar(s: dict, start: str | None) -> None:
    """
    Set, change or remove the start date.
    Day numbers become dates when the first date is set, and the other way round.
    A block with a real date keeps its date when the start date moves.
    """
    old, new = Calendar(s["start"], s["off"]), Calendar(start, s["off"])
    if bool(s["start"]) != bool(start):
        def turn(d):
            return new.date_of(old.day_of(date.fromisoformat(d))).isoformat()
        first = old.date_of(1).isoformat()
        for x in s["blocks"]:
            x["dates"] = sorted({turn(d) for d in x["dates"] if d >= first and old.works(date.fromisoformat(d))})
            x["from"] = turn(x["from"]) if x["from"] else None
        s["blocks"] = [x for x in s["blocks"] if x["dates"] or x["from"]]
    if s.get("pretend"):
        p = date.fromisoformat(s["pretend"])
        s["pretend"] = (new.date_of(old.day_of(p)) if p >= old.date_of(1) else new.date_of(1) - timedelta(days=1)).isoformat()
    s["start"] = start


def test_state() -> dict:
    """Sample data for the test copy: day 3, the first two days are finished."""
    s = new_state()
    s["pretend"] = Calendar(None).date_of(3).isoformat()
    s["done"] = {b: {"day": d, "at": utc(), "by": "installer"} for b, d in s["plan"].items() if d < 3}
    return s


# ---------------------------------------------------------------- start
def init() -> None:
    with db().connect() as c:
        empty = c.execute(text("SELECT COUNT(*) FROM plan_state")).scalar() == 0
    if empty and backup.on():
        backup.restore_newest()
    first = test_state() if TEST_COPY else new_state()
    check(first, site_day(first))
    s = json.dumps(first)
    with db().begin() as c:
        c.execute(text("INSERT INTO plan_state(id, revision, state, updated_at) "
                       "VALUES (1, 1, :s, :t) ON CONFLICT DO NOTHING"), {"s": s, "t": utc()})
        c.execute(text(
            "INSERT INTO plan_change(revision, at, role, op, kind, note, moves, state) "
            "SELECT 1, :t, 'inovues', 'start', 'first', 'First plan', '[]', :s "
            "WHERE NOT EXISTS (SELECT 1 FROM plan_change)"), {"s": s, "t": utc()})
        for r in ROLES + (("showcase",) if TEST_COPY else ()):
            c.execute(text("INSERT INTO access_key(role, key, created_at) VALUES (:r, :k, :t) "
                           "ON CONFLICT DO NOTHING"),
                      {"r": r, "k": secrets.token_urlsafe(18), "t": utc()})
        k = os.environ.get("INOVUES_KEY", "")
        if len(k) >= 20:       # the owner's link survives, whatever happens to the table
            c.execute(text("UPDATE access_key SET key = :k WHERE role = 'inovues' AND key <> :k"),
                      {"k": k})


def role_of(key: str) -> str | None:
    if not key or len(key) > 100:
        return None
    with db().connect() as c:
        return c.execute(text("SELECT role FROM access_key WHERE key = :k"), {"k": key}).scalar()


def keys() -> dict:
    with db().connect() as c:
        return {r: k for r, k in c.execute(text("SELECT role, key FROM access_key"))}


def read(c=None) -> tuple[int, dict]:
    q = text("SELECT revision, state FROM plan_state WHERE id = 1")
    if c is None:
        with db().connect() as c2:
            rev, s = c2.execute(q).one()
    else:
        rev, s = c.execute(q).one()
    return rev, json.loads(s)


# ---------------------------------------------------------------- names
def room_name(r: str) -> str:
    return f"{ROOMS[r][4]} ({r})" if ROOMS[r][4] else r


def nice(d: str) -> str:
    x = date.fromisoformat(d)
    if x.year < 2010:
        return f"Day {Calendar(None).day_of(x)}"
    return x.strftime("%a, %b ") + str(x.day)


# ---------------------------------------------------------------- changes
def _dates(state, now, dates, open_from):
    try:
        got = sorted({date.fromisoformat(d) for d in dates or []})
        frm = date.fromisoformat(open_from) if open_from else None
    except (TypeError, ValueError):
        raise PlanError("This date is not valid.")
    if any(d < now for d in got) or (frm and frm < now):
        raise PlanError("This date is in the past.")
    if any(d > now + timedelta(days=730) for d in got + ([frm] if frm else [])):
        raise PlanError("This date is too far away.")
    if not got and not frm:
        raise PlanError("Select at least one day.")
    return [] if frm else [d.isoformat() for d in got], frm.isoformat() if frm else None


def _with_block(state, now, room, dates, open_from, by):
    if room not in ROOMS:
        raise PlanError("This room does not exist.")
    if all(b in state["done"] for b in ROOM_BAYS[room]):
        raise PlanError(f"{room_name(room)} is finished already.")
    dates, frm = _dates(state, now, dates, open_from)
    mine = [x for x in state["blocks"] if x["room"] == room]
    dates = [d for d in dates if not any(d in x["dates"] or (x["from"] and d >= x["from"]) for x in mine)]
    if (frm and any(x["from"] and x["from"] <= frm for x in mine)) or (not frm and not dates):
        raise PlanError(f"{room_name(room)} is blocked already on these days.")
    s = copy.deepcopy(state)
    s["blocks"].append({"id": s["next_id"], "room": room, "dates": dates, "from": frm, "by": by})
    s["next_id"] += 1
    return s


def options(state, now, room, dates, open_from, by) -> list[dict]:
    """Up to 3 ways to handle a block. The first one is the best one."""
    s, out, seen = _with_block(state, now, room, dates, open_from, by), [], set()
    for pick in range(8):
        p = Plan(s, now)
        c = p.repair(pick)
        if c is False:
            break
        mv = moves(state["plan"], p.a)
        key = json.dumps(mv)
        if key in seen:
            continue
        seen.add(key)
        o = {"id": key, "moves": mv, "plan": p.a, "state": s, "day": c[2] if c else None}
        if c and c[2]:
            z, a = panels(p.on(c[2])), panels(Plan(state, now).on(c[2]))
            o["bring"] = {k: z[k] - a.get(k, 0) for k in z if z[k] > a.get(k, 0)}
        out.append(o)
        if len(out) == 3 or not mv:
            break
    return out


def _bay(state, args):
    b = str(args.get("bay", ""))
    if b not in BAYS:
        raise PlanError("This work does not exist.")
    return b


def _names(b):
    return ", ".join(BAYS[b]["r"])


def op_block(s, now, role, a):
    room = a.get("room")
    opts = options(s, now, room, a.get("dates"), a.get("from"), role)
    o = next((x for x in opts if x["id"] == a.get("option")), None)
    if a.get("option") is None and opts:
        o = opts[0]
    if not o:
        raise Conflict("The plan changed a moment ago. Look at the new alternatives and select again.")
    n = o["state"]
    n["plan"] = o["plan"]
    x = n["blocks"][-1]
    days = "from " + nice(x["from"]) + " until released" if x["from"] else ", ".join(nice(d) for d in x["dates"])
    return n, "plan", f"{room_name(room)} blocked by the {role}: {days}"


def op_release(s, now, role, a):
    x = next((x for x in s["blocks"] if x["id"] == a.get("id")), None)
    if not x:
        raise Conflict("This room is released already.")
    s["blocks"].remove(x)
    p = Plan(s, now)
    p.repair()
    s["plan"] = p.a
    return s, "plan", f"{room_name(x['room'])} released by the {role}"


def op_done(s, now, role, a):
    b, p = _bay(s, a), Plan(s, now)
    if b in s["done"]:
        return None                                  # already saved, nothing to do
    if not 0 < p.a[b] <= p.today:
        raise PlanError("This work is not planned for today. Add it to today first.")
    s["done"][b] = {"day": p.a[b], "at": utc(), "by": role}
    return s, "done", f"{_names(b)} finished"


def op_undone(s, now, role, a):
    b = _bay(s, a)
    if b not in s["done"]:
        return None
    del s["done"][b]
    p = Plan(s, now)
    p.repair()
    s["plan"] = p.a
    return s, "done", f"{_names(b)} is not finished"


def op_carry(s, now, role, a):
    """Work from an earlier day that is not finished gets a new day, today if possible."""
    b, p = _bay(s, a), Plan(s, now)
    if b in s["done"] or not 0 < p.a[b] < p.today:
        raise Conflict("This work has a new day already.")
    was, p.a[b] = p.a[b], 0
    c = p.places(b, today_too=p.cal.works(now), per_day=30)
    if c:
        p.apply(c[0])
    s["plan"] = p.a
    return s, "plan", f"{_names(b)} not finished on day {was}"


def op_pull(s, now, role, a):
    b, p = _bay(s, a), Plan(s, now)
    if not p.started:
        raise PlanError("The work has not started yet.")
    if b in s["done"] or 0 < p.a[b] <= p.today:
        raise Conflict("This work is in today's plan already.")
    if p.bad(b, p.today):
        raise Conflict("The hospital blocked this room today.")
    over = p.load(p.today) + BAYS[b]["q"] > p.cap(p.today)
    s["pulled"][b] = {"day": p.today, "from": p.a[b], "over": over}
    if not over:
        s["pulled"][b]["day"] = 0                   # inside the limit, so it counts as normal work
    p.a[b] = p.today
    s["pulled"][b]["on"] = p.today
    s["plan"] = p.a
    return s, "plan", f"{_names(b)} added to today, because the crew finished early"


def op_putback(s, now, role, a):
    b, p = _bay(s, a), Plan(s, now)
    x = s["pulled"].get(b)
    if not x or b in s["done"] or p.a[b] != p.today:
        raise Conflict("This work cannot go back.")
    p.a[b], d = 0, x["from"]
    if d > p.today and not p.bad(b, d) and p.load(d) + BAYS[b]["q"] <= p.cap(d):
        p.a[b] = d
    p.repair()
    s["plan"] = p.a
    return s, "plan", f"{_names(b)} taken out of today"


def op_limits(s, now, role, a):
    try:
        caps = [int(x) for x in a.get("caps")]
        assert len(caps) == 5 and all(25 <= c <= 200 for c in caps)
    except (TypeError, ValueError, AssertionError):
        raise PlanError("Each limit must be a number from 25 to 200.")
    if caps == s["caps"]:
        return None
    s["caps"] = caps
    p = Plan(s, now)
    p.repair()
    s["plan"] = p.a
    return s, "plan", "Panel limits changed to " + ", ".join(map(str, caps))


def op_start(s, now, role, a):
    if s["done"]:
        raise PlanError("The start date cannot change, because work is finished already. Use days off instead.")
    if a.get("date") is None:
        if not s["start"]:
            return None
        move_calendar(s, None)
        note = "Start date removed. The plan counts days again"
    else:
        try:
            d = date.fromisoformat(a["date"])
        except (TypeError, ValueError):
            raise PlanError("This date is not valid.")
        if d.weekday() > 4:
            raise PlanError("The start date must be a weekday.")
        if abs((d - real_day()).days) > 730:
            raise PlanError("This date is too far away.")
        if d.isoformat() == s["start"]:
            return None
        move_calendar(s, d.isoformat())
        note = f"Start date set to {nice(s['start'])}, {d.year}"
    p = Plan(s, site_day(s))
    p.repair()
    s["plan"] = p.a
    return s, "plan", note


def op_dayoff(s, now, role, a):
    try:
        d = date.fromisoformat(a.get("date"))
    except (TypeError, ValueError):
        raise PlanError("This date is not valid.")
    if not s["start"]:
        raise PlanError("Set the start date first.")
    if d < now or d > now + timedelta(days=730):
        raise PlanError("Select a date from today on.")
    iso, on = d.isoformat(), bool(a.get("off"))
    if on == (iso in s["off"]):
        return None
    if d.weekday() > 4:
        raise PlanError("Weekends are not work days already.")
    p = Plan(s, now)
    if d == now and any(p.a[b] == p.today for b in s["done"]):
        raise PlanError("Work is finished today already, so today cannot be a day off.")
    s["off"] = sorted(s["off"] + [iso]) if on else [x for x in s["off"] if x != iso]
    p = Plan(s, now)
    p.repair()
    s["plan"] = p.a
    return s, "plan", f"{nice(iso)} is {'a day off' if on else 'a work day again'}"


def op_tighten(s, now, role, a):
    p = Plan(s, now)
    was = p.last()
    p.tighten()
    if p.last() == was:
        raise PlanError("The plan cannot be shorter with these limits and blocks.")
    s["plan"] = p.a
    return s, "plan", f"Plan made shorter: {was} to {p.last()} work days"


def op_pretend(s, now, role, a):
    if not TEST_COPY:
        raise PlanError("This is possible only in the test copy.")
    try:
        d = date.fromisoformat(a.get("date"))
    except (TypeError, ValueError):
        raise PlanError("This date is not valid.")
    s["pretend"] = d.isoformat()
    t = Plan(s, d).today
    s["done"] = {b: v for b, v in s["done"].items() if s["plan"][b] <= t}
    p = Plan(s, d)
    p.repair()
    s["plan"] = p.a
    return s, "test", f"Test date set to {nice(s['pretend'])}"


def op_reset(s, now, role, a):
    if not TEST_COPY:
        raise PlanError("This is possible only in the test copy.")
    n = test_state()
    n["next_id"] = s["next_id"]
    return n, "reset", "Test copy started again"


OPS = {"reset": (op_reset, ROLES), "block": (op_block, ROLES), "release": (op_release, ("hospital", "inovues")),
       "done": (op_done, ("installer", "inovues")), "undone": (op_undone, ("installer", "inovues")),
       "carry": (op_carry, ("installer", "inovues")), "pull": (op_pull, ("installer", "inovues")),
       "putback": (op_putback, ("installer", "inovues")), "limits": (op_limits, ("inovues",)),
       "start": (op_start, ("inovues",)), "dayoff": (op_dayoff, ("inovues",)),
       "tighten": (op_tighten, ("inovues",)), "pretend": (op_pretend, ROLES)}


def _back(c, s, target_state, now):
    """An earlier plan, but finished work stays finished."""
    n = json.loads(target_state)
    if s["done"] and n["start"] != s["start"]:       # the date is fixed since the first finished work
        move_calendar(n, s["start"])
    n["done"] = s["done"]
    if "pretend" in s:                               # stay on the same day number
        t = {"start": s["start"], "off": s["off"], "blocks": [], "pretend": s["pretend"]}
        move_calendar(t, n["start"])
        n["pretend"] = t["pretend"]
    n["next_id"] = max(n["next_id"], s["next_id"])
    for b in s["done"]:
        n["plan"][b] = s["plan"][b]
        if b in s["pulled"]:
            n["pulled"][b] = s["pulled"][b]
    if s["done"]:
        past = [d for d in s["off"] if d < now.isoformat()]
        n["off"] = sorted(set(past) | {d for d in n["off"] if d >= now.isoformat()})
    p = Plan(n, site_day(n))
    for b in p.a:                                    # nothing goes back to a day that is over
        if b not in n["done"] and 0 < p.a[b] < p.today and s["plan"][b] >= p.today:
            p.a[b] = 0
    p.repair()
    n["plan"] = p.a
    return n


def change(role: str, op: str, args: dict, request_id: str) -> int:
    """Do one change and return the new revision."""
    if op not in ("undo", "restore") and op not in OPS:
        raise PlanError("Unknown action.")
    if op in ("undo", "restore") and role != "inovues" or op in OPS and role not in OPS[op][1]:
        raise PermissionError
    for _ in range(12):
        try:
            with db().begin() as c:
                dup = c.execute(text("SELECT revision FROM plan_change WHERE request_id = :r"),
                                {"r": request_id}).scalar()
                if dup:
                    return dup
                rev, old = read(c)
                now, undone = site_day(old), None
                s = copy.deepcopy(old)
                if op == "undo":
                    t = c.execute(text("SELECT revision, note FROM plan_change WHERE kind = 'plan' "
                                       "AND undone_by IS NULL ORDER BY revision DESC LIMIT 1")).first()
                    if not t:
                        raise PlanError("There is nothing to undo.")
                    if args.get("revision") not in (None, t[0]):
                        raise Conflict("The plan changed a moment ago. Look at the last change again.")
                    before = c.execute(text("SELECT state FROM plan_change WHERE revision < :r "
                                            "ORDER BY revision DESC LIMIT 1"), {"r": t[0]}).scalar()
                    res, undone = (_back(c, s, before, now), "undo", "Undone: " + t[1]), t[0]
                elif op == "restore":
                    t = c.execute(text("SELECT state, at FROM plan_change WHERE revision = :r"),
                                  {"r": int(args.get("revision", 0))}).first()
                    if not t:
                        raise PlanError("This version does not exist.")
                    res = _back(c, s, t[0], now), "plan", f"Went back to version {int(args['revision'])}"
                else:
                    res = OPS[op][0](s, now, role, args)
                if res is None:
                    return rev
                n, kind, note = res
                n["pulled"] = {b: v for b, v in n["pulled"].items() if n["plan"][b] == v["on"]}
                today = site_day(n)
                check(n, today)
                js = json.dumps(n)
                hit = c.execute(text("UPDATE plan_state SET revision = :n, state = :s, updated_at = :t "
                                     "WHERE id = 1 AND revision = :o"),
                                {"n": rev + 1, "s": js, "t": utc(), "o": rev}).rowcount
                if hit != 1:
                    raise _Again
                c.execute(text(
                    "INSERT INTO plan_change(revision, at, role, op, kind, note, moves, state, request_id) "
                    "VALUES (:v, :t, :r, :o, :k, :n, :m, :s, :q)"),
                    {"v": rev + 1, "t": utc(), "r": role, "o": op, "k": kind, "n": note,
                     "m": json.dumps(moves(old["plan"], n["plan"])), "s": js, "q": request_id})
                if kind == "reset":
                    c.execute(text("UPDATE plan_change SET undone_by = :n WHERE revision < :n "
                                   "AND undone_by IS NULL"), {"n": rev + 1})
                if undone:
                    c.execute(text("UPDATE plan_change SET undone_by = :n WHERE revision = :r"),
                              {"n": rev + 1, "r": undone})
                return rev + 1
        except (_Again, IntegrityError):
            continue                                 # someone else was faster: use the newer plan
    raise Conflict("Many people change the plan right now. Try again.")


class _Again(Exception):
    pass


# ---------------------------------------------------------------- reading
def view(role: str) -> dict:
    """All that one screen needs, in one answer."""
    with db().connect() as c:
        rev, s = read(c)
        rows = c.execute(text("SELECT revision, at, role, note, moves, kind, undone_by FROM plan_change "
                              "WHERE kind <> 'first' ORDER BY revision DESC LIMIT 200")).all()
    now = site_day(s)
    p = Plan(s, now)
    last = p.last()
    n = last + 45
    out = {"revision": rev, "role": role, "test": TEST_COPY, "date": now.isoformat(),
           "today": p.today, "started": p.started, "workday": p.cal.works(now),
           "start": s["start"], "dates": [p.cal.date_of(i).isoformat() for i in range(1, n)],
           "plan": s["plan"], "caps": s["caps"], "off": s["off"], "blocks": s["blocks"],
           "done": {b: v["day"] for b, v in s["done"].items()}, "pulled": s["pulled"], "total": TOTAL,
           "open": [b for b, d in s["plan"].items() if 0 < d < p.today and b not in s["done"]],
           "next": p.next_bays() if role != "hospital" and p.started else []}
    if role != "hospital":
        log = [{"revision": r[0], "at": r[1], "role": r[2], "note": r[3], "moves": json.loads(r[4]),
                "kind": r[5], "undone": bool(r[6])} for r in rows if r[5] != "done"]
        out["log"] = log[:60]
    if role == "inovues":
        k = keys()
        out["keys"] = {r: k[r] for r in ROLES}
        if TEST_COPY:
            out["showcase"] = k.get("showcase")
        out["backup"] = {"on": backup.on(), "last": backup.last(), "error": backup.last_error}
    return out


def new_key(role: str) -> None:
    if role not in ("hospital", "installer"):
        raise PlanError("Only the hospital link and the installer link can change here.")
    with db().begin() as c:
        c.execute(text("UPDATE access_key SET key = :k, created_at = :t WHERE role = :r"),
                  {"k": secrets.token_urlsafe(18), "t": utc(), "r": role})


def export() -> dict:
    with db().connect() as c:
        rev, s = read(c)
        rows = c.execute(text("SELECT revision, at, role, op, kind, note, moves, undone_by "
                              "FROM plan_change ORDER BY revision")).mappings().all()
    return {"saved_at": utc(), "revision": rev, "state": s, "changes": [dict(r) for r in rows]}
