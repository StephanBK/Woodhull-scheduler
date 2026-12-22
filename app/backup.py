"""
Backups to a storage bucket, outside the database.

  When     every day, and at most 30 minutes after a change
  What     the plan, the full history with every version, and the private links
  Check    each file is read back and compared before it counts as a backup
  Restore  if the database is empty at the start (new or lost), the app loads the
           newest good backup by itself. If the storage does not answer, the app
           does not start with an empty plan. It stops and tries again.

By hand:   python -m app.backup list | now | restore KEY --replace
"""
import gzip
import json
import logging
import os
import sys
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.db import engine as db

log = logging.getLogger("woodhull.backup")
TABLES = {"plan_state": ["id", "revision", "state", "updated_at"],
          "plan_change": ["revision", "at", "role", "op", "kind", "note", "moves", "state", "request_id", "undone_by"],
          "access_key": ["role", "key", "created_at"]}
EVERY = timedelta(minutes=30)
last_error: str | None = None
_client = None


def on() -> bool:
    return bool(os.environ.get("BACKUP_BUCKET"))


def s3():
    global _client
    if _client is None:
        import boto3
        from botocore.config import Config
        e = os.environ
        _client = boto3.client(
            "s3", endpoint_url=e["BACKUP_ENDPOINT"], region_name=e.get("BACKUP_REGION") or "auto",
            aws_access_key_id=e["BACKUP_KEY_ID"], aws_secret_access_key=e["BACKUP_SECRET"],
            config=Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 3, "mode": "standard"},
                          request_checksum_calculation="when_required", response_checksum_validation="when_required"))
    return _client


def _bucket():
    return os.environ["BACKUP_BUCKET"]


def dump() -> dict:
    with db().connect() as c:
        if db().dialect.name == "postgresql":       # all tables from the same moment
            c.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        return {t: [dict(r) for r in c.execute(text(f"SELECT {', '.join(cols)} FROM {t}")).mappings()]
                for t, cols in TABLES.items()}


def make() -> dict:
    global last_error
    try:
        d = dump()
        now, rev = datetime.now(timezone.utc), d["plan_state"][0]["revision"]
        body = gzip.compress(json.dumps(d).encode())
        key = f"plan/{now:%Y-%m-%d}/{now:%H%M%S}-v{rev}.json.gz"
        s3().put_object(Bucket=_bucket(), Key=key, Body=body, ContentType="application/gzip")
        if s3().get_object(Bucket=_bucket(), Key=key)["Body"].read() != body:
            raise RuntimeError("the saved file is not the same")
        with db().begin() as c:
            c.execute(text("INSERT INTO backup_log(at, file, revision, bytes) VALUES (:a, :f, :r, :b) "
                           "ON CONFLICT DO NOTHING"),
                      {"a": now.isoformat(timespec="seconds"), "f": key, "r": rev, "b": len(body)})
        last_error = None
        log.warning("backup saved: %s, %s bytes", key, len(body))
        return {"file": key, "revision": rev, "bytes": len(body)}
    except Exception as e:
        last_error = type(e).__name__
        log.error("backup failed: %s", e)
        raise


def last():
    with db().connect() as c:
        r = c.execute(text("SELECT at, revision FROM backup_log ORDER BY at DESC LIMIT 1")).first()
    return {"at": r[0], "revision": r[1]} if r else None


def due(now=None) -> bool:
    now, b = now or datetime.now(timezone.utc), last()
    if not b:
        return True
    at = datetime.fromisoformat(b["at"])
    with db().connect() as c:
        rev = c.execute(text("SELECT revision FROM plan_state")).scalar()
    return now.date() != at.date() or (rev != b["revision"] and now - at >= EVERY)


def files() -> list[str]:
    out, more = [], {}
    while True:
        r = s3().list_objects_v2(Bucket=_bucket(), Prefix="plan/", **more)
        out += [x["Key"] for x in r.get("Contents", [])]
        if not r.get("IsTruncated"):
            return sorted(out)
        more = {"ContinuationToken": r["NextContinuationToken"]}


def load(key: str) -> dict:
    """Read one backup and check it completely."""
    from app.engine import check
    from app.store import site_day
    d = json.loads(gzip.decompress(s3().get_object(Bucket=_bucket(), Key=key)["Body"].read()))
    state = json.loads(d["plan_state"][0]["state"])
    check(state, site_day(state))
    if set(d) != set(TABLES) or max(r["revision"] for r in d["plan_change"]) != d["plan_state"][0]["revision"]:
        raise ValueError("the backup is not complete")
    return d


def write(d: dict, replace=False) -> None:
    with db().begin() as c:
        for t, cols in TABLES.items():
            if replace:
                c.execute(text(f"DELETE FROM {t}"))
            for r in d[t]:
                c.execute(text(f"INSERT INTO {t}({', '.join(cols)}) VALUES ({', '.join(':' + x for x in cols)})"), r)


def restore_newest() -> str | None:
    """Load the newest backup that is good. None if there is no backup yet."""
    keys = files()
    for k in reversed(keys):
        try:
            d = load(k)
        except (AssertionError, ValueError, KeyError, IndexError, OSError, EOFError) as e:
            log.error("backup %s is damaged: %s", k, e)
            continue
        write(d)
        log.warning("database was empty, restored from %s", k)
        return k
    if keys:
        raise RuntimeError("All backups are damaged. The app does not start with an empty plan.")
    return None


def run_forever(stop: threading.Event) -> None:
    while not stop.wait(20):
        try:
            if due():
                make()
        except Exception as e:                       # never stop trying
            log.error("backup check: %s", e)
        if stop.wait(280):
            return


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["list"]:
        print("\n".join(files()) or "no backups")
    elif a[:1] == ["now"]:
        print(make())
    elif a[:1] == ["restore"] and len(a) == 3 and a[2] == "--replace":
        write(load(a[1]), replace=True)
        print("restored", a[1])
    else:
        print(__doc__)
