"""Each test gets its own empty database. TEST_PG_URL runs the tests on Postgres."""
import os
import uuid

import pytest
from sqlalchemy import create_engine, text


def dated(store):
    import json

    from app.db import engine
    _, st = store.read()
    store.move_calendar(st, "2027-01-11")
    assert st["pretend"] == "2027-01-13"
    with engine().begin() as c:
        for t in ("plan_state", "plan_change"):
            c.execute(text(f"UPDATE {t} SET state = :s"), {"s": json.dumps(st)})


@pytest.fixture
def client(tmp_path, monkeypatch, request):
    base = os.environ.get("TEST_PG_URL")
    if base:
        name = "t_" + uuid.uuid4().hex[:12]
        admin = create_engine(base, isolation_level="AUTOCOMMIT")
        with admin.connect() as c:
            c.execute(text(f"CREATE DATABASE {name}"))
        url = base.rsplit("/", 1)[0] + "/" + name
    else:
        url = f"sqlite:///{tmp_path}/t.db"
    monkeypatch.setenv("DATABASE_URL", url)
    import app.db
    import app.store
    app.db._engine = None
    monkeypatch.setattr(app.store, "TEST_COPY", True)   # so that tests can choose the date
    from fastapi.testclient import TestClient

    from app.main import app as web
    with TestClient(web, raise_server_exceptions=False) as c:
        c.k = app.store.keys()
        if "days" not in request.keywords:              # most tests use real dates: today is day 3
            dated(app.store)
        yield c
    app.db._engine.dispose()
    app.db._engine = None
    if base:
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
        admin.dispose()


@pytest.fixture
def do(client):
    def _do(role, op, ok=200, rid=None, **args):
        if "frm" in args:
            args["from"] = args.pop("frm")
        r = client.post("/api/change", headers={"X-Key": client.k[role]},
                        json={"op": op, "args": args, "request_id": rid or uuid.uuid4().hex})
        assert r.status_code == ok, r.text
        return r.json()
    return _do


@pytest.fixture
def plan(client):
    return lambda role="inovues": client.get("/api/plan", headers={"X-Key": client.k[role]}).json()
