"""
Woodhull floor scheduler: one server, one database, three private links.

  /hospital/<key>    the schedule for the next days, block and release rooms
  /installer/<key>   what to bring up, rooms in walking order, print, next rooms
  /inovues/<key>     the whole plan, limits, dates, history, undo
"""
import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from app import backup, store
from app.db import engine as db
from app.engine import FLOOR, PlanError, check
from app.migrate import apply_all

log = logging.getLogger("woodhull")
WEB = Path(__file__).resolve().parent.parent / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    for i in range(10):                              # the database can start later than the app
        try:
            apply_all()
            store.init()
            break
        except (OperationalError, PoolTimeout):
            if i == 9:
                raise
            time.sleep(2)
    stop = threading.Event()
    if backup.on():
        threading.Thread(target=backup.run_forever, args=(stop,), daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="Woodhull floor scheduler", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def headers(req: Request, call_next):
    r = await call_next(req)
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "SAMEORIGIN"           # the showcase shows the pages in frames
    if req.url.path.startswith("/api/"):
        r.headers["Cache-Control"] = "no-store"
    return r


def fail(status, message, code=None):
    return JSONResponse({"error": message, "code": code}, status)


@app.exception_handler(PlanError)
async def plan_error(_, e):
    return fail(409, str(e), "conflict" if isinstance(e, store.Conflict) else "rule")


@app.exception_handler(PermissionError)
async def not_allowed(_, e):
    return fail(403, "This link cannot do this.")


@app.exception_handler(AssertionError)
async def broken_rule(_, e):
    log.error("change refused, rule broken: %s", e)
    return fail(500, "The change was not saved, because the new plan breaks a rule: " + str(e))


@app.exception_handler(DBAPIError)
@app.exception_handler(PoolTimeout)
async def db_down(_, e):
    log.error("database: %s", e)
    return fail(503, "The database does not answer. Nothing was changed. Try again.")


def who(key: str | None) -> str:
    role = store.role_of(key or "")
    if role not in store.ROLES:
        raise BadKey
    return role


class BadKey(Exception):
    pass


@app.exception_handler(BadKey)
async def bad_key(_, e):
    return fail(401, "This link does not work. Ask INOVUES for a new link.")


class Change(BaseModel):
    op: str = Field(max_length=20)
    args: dict = {}
    request_id: str = Field(min_length=8, max_length=80)


class Block(BaseModel):
    room: str = Field(max_length=10)
    dates: list[str] = Field(default=[], max_length=300)
    from_: str | None = Field(default=None, alias="from")


@app.get("/api/health")
def health():
    """Railway starts a new version only if this answers 200."""
    with db().connect() as c:
        c.execute(text("SELECT 1"))
    rev, s = store.read()
    check(s, store.site_day(s))
    return {"status": "ok", "revision": rev}


@app.get("/api/floor")
def floor(x_key: str | None = Header(default=None)):
    who(x_key)
    return FLOOR


@app.get("/api/plan")
def plan(x_key: str | None = Header(default=None), if_none_match: str | None = Header(default=None)):
    v = store.view(who(x_key))
    links = "".join(k[-4:] for k in v["keys"].values()) + str(v["backup"]["last"] or "")[8:27] if "keys" in v else ""
    links = "".join(x for x in links if x.isalnum())
    tag = f'"{v["role"]}-{v["revision"]}-{v["date"]}-{links}"'
    if if_none_match and if_none_match.removeprefix("W/") == tag:
        return Response(status_code=304)
    return JSONResponse(v, headers={"ETag": tag})


@app.post("/api/options")
def options(b: Block, x_key: str | None = Header(default=None)):
    role = who(x_key)
    _, s = store.read()
    o = store.options(s, store.site_day(s), b.room, b.dates, b.from_, role)
    return [{k: v for k, v in x.items() if k not in ("plan", "state")} for x in o]


@app.post("/api/change")
def change(ch: Change, x_key: str | None = Header(default=None)):
    role = who(x_key)
    rev = store.change(role, ch.op, ch.args, ch.request_id)
    v = store.view(role)
    v["saved"] = rev
    return v


@app.post("/api/link/{role}")
def link(role: str, x_key: str | None = Header(default=None)):
    if who(x_key) != "inovues":
        raise PermissionError
    store.new_key(role)
    return store.view("inovues")


@app.get("/api/export")
def export(x_key: str | None = Header(default=None)):
    if who(x_key) != "inovues":
        raise PermissionError
    return store.export()


@app.post("/api/backup")
def backup_now(x_key: str | None = Header(default=None)):
    if who(x_key) != "inovues":
        raise PermissionError
    if not backup.on():
        raise PlanError("The backup storage is not set up.")
    try:
        backup.make()
    except DBAPIError:
        raise
    except Exception:
        return fail(503, "The backup failed. The app tries again by itself every 5 minutes.")
    return store.view("inovues")


@app.get("/sw.js")
def sw():
    return FileResponse(WEB / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/app.js")
def js():
    return FileResponse(WEB / "app.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/showcase/{key}")
def showcase(key: str):
    """All three screens on one page. Only in the test copy."""
    if not store.TEST_COPY:
        return HTMLResponse("Not found", 404)
    return FileResponse(WEB / "showcase.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/showcase")
def showcase_links(x_key: str | None = Header(default=None)):
    if not store.TEST_COPY or store.role_of(x_key or "") != "showcase":
        raise BadKey
    return {r: k for r, k in store.keys().items() if r in store.ROLES}


@app.get("/{role}/{key}")
def page(role: str, key: str):
    if role not in store.ROLES:
        return HTMLResponse("Not found", 404)
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/")
def root():
    return HTMLResponse("<!DOCTYPE html><meta name=viewport content='width=device-width'><title>Woodhull</title>"
                        "<p style='font:18px sans-serif;padding:24px'>Open the private link that INOVUES sent to you.</p>")
