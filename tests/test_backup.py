import gzip
import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app import backup, store
from app.db import engine


class Storage:
    """A small copy of the storage service, in memory."""
    def __init__(self):
        self.f, self.down = {}, False

    def _up(self):
        if self.down:
            raise ConnectionError("storage does not answer")

    def put_object(self, Bucket, Key, Body, **_):
        self._up()
        self.f[Key] = Body

    def get_object(self, Bucket, Key):
        self._up()
        return {"Body": io.BytesIO(self.f[Key])}

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None):
        self._up()
        k = sorted(self.f)
        i = int(ContinuationToken or 0)
        more = i + 2 < len(k)
        return {"Contents": [{"Key": x} for x in k[i:i + 2]], "IsTruncated": more, "NextContinuationToken": str(i + 2)}


@pytest.fixture
def storage(client, monkeypatch):
    s = Storage()
    monkeypatch.setenv("BACKUP_BUCKET", "b")
    monkeypatch.setattr(backup, "_client", s)
    monkeypatch.setattr(backup, "last_error", None)
    return s


def wipe():
    with engine().begin() as c:
        for t in (*backup.TABLES, "backup_log"):
            c.execute(text(f"DELETE FROM {t}"))


def test_lost_database_comes_back_by_itself(client, do, storage):
    do("hospital", "block", room="RM-23", dates=["2027-01-13"])
    b = next(b for b, d in store.read()[1]["plan"].items() if d == 3)
    do("installer", "done", bay=b)
    want, keys = store.read(), store.keys()
    backup.make()
    wipe()
    store.init()
    assert store.read() == want and store.keys() == keys       # same plan, same private links
    p = do("inovues", "undo")                                    # history works too
    assert not p["blocks"] and b in p["done"]


def test_damaged_file_is_skipped(client, do, storage):
    backup.make()
    good = store.read()
    storage.f["plan/2099-01-01/000000-v9.json.gz"] = b"broken"
    storage.f["plan/2099-01-02/000000-v9.json.gz"] = gzip.compress(json.dumps({"plan_state": []}).encode())
    wipe()
    store.init()
    assert store.read() == good


def test_no_empty_plan_when_storage_fails(client, storage):
    backup.make()
    wipe()
    storage.down = True
    with pytest.raises(ConnectionError):
        store.init()
    with engine().connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM plan_state")).scalar() == 0


def test_when_a_backup_is_due(client, do, storage):
    now = datetime.now(timezone.utc)
    assert backup.due()
    backup.make()
    at = datetime.fromisoformat(backup.last()["at"])
    assert not backup.due(at + timedelta(seconds=1))
    assert backup.due(at + timedelta(days=1))
    do("hospital", "block", room="RM-23", dates=["2027-01-13"])
    if (at + timedelta(minutes=31)).date() == at.date():
        assert not backup.due(at + timedelta(minutes=5)) and backup.due(at + timedelta(minutes=31))


def test_failed_backup_is_shown_and_harmless(client, do, storage, plan):
    storage.down = True
    h = {"X-Key": client.k["inovues"]}
    assert client.post("/api/backup", headers=h).status_code == 503
    assert plan()["backup"]["error"] and not plan()["backup"]["last"]
    do("hospital", "block", room="RM-23", dates=["2027-01-13"])   # the app still works
    storage.down = False
    assert client.post("/api/backup", headers=h).json()["backup"]["last"]["revision"] == 2
    assert client.post("/api/backup", headers={"X-Key": client.k["hospital"]}).status_code == 403


def test_restore_by_hand(client, do, storage):
    f = backup.make()["file"]
    first = store.read()
    do("hospital", "block", room="RM-23", dates=["2027-01-13"])
    backup.write(backup.load(f), replace=True)
    assert store.read() == first


def test_app_without_start_date(client, do, plan, monkeypatch):
    """The start date is not known yet. All pages work, and the date can be set and changed later."""
    monkeypatch.setattr(store, "TEST_COPY", False)
    with engine().begin() as c:
        c.execute(text("DELETE FROM plan_state"))
        c.execute(text("DELETE FROM plan_change"))
    store.init()
    for r in store.ROLES:
        p = plan(r)
        assert p["start"] is None and p["dates"] == [] and not p["started"] and not p["open"]
    do("hospital", "block", 409, room="RM-23", dates=["2027-03-03"])
    do("installer", "pull", 409, bay="15")
    today = store.site_day({})
    d = today + timedelta(days=30)
    while d.weekday() > 4:
        d += timedelta(days=1)
    p = do("inovues", "start", date=d.isoformat())
    assert p["dates"][0] == d.isoformat() and not p["started"]
    p = do("hospital", "block", room="RM-23", dates=[p["dates"][2]])
    assert p["plan"]["15"] != 3
    later = d + timedelta(days=14)
    p = do("inovues", "start", date=later.isoformat())             # moved, the block stays on its date
    assert p["dates"][0] == later.isoformat() and len(p["blocks"]) == 1


def test_real_storage_client_can_be_built(monkeypatch):
    """Uses the installed library, not the copy in memory. Makes a signed address, no network."""
    for k, v in {"BACKUP_BUCKET": "b1", "BACKUP_ENDPOINT": "https://storage.example", "BACKUP_REGION": "auto",
                 "BACKUP_KEY_ID": "x", "BACKUP_SECRET": "y"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(backup, "_client", None)
    url = backup.s3().generate_presigned_url("get_object", Params={"Bucket": "b1", "Key": "plan/a"})
    assert "storage.example" in url and "/plan/a?" in url and "X-Amz-Signature=" in url
