# Woodhull floor scheduler

One app for the INOVUES SWR installation on the 5th floor of Woodhull Hospital: 83 bays, 1,134 panels.

| Link | What it does |
|---|---|
| `/hospital/<key>` | Schedule for the next days. Block and release rooms. |
| `/installer/<key>` | What to bring up, rooms in walking order, finished marks, next rooms, print sheet. |
| `/inovues/<key>` | Whole plan, limits, start date, days off, private links, history, undo. |

Without a start date the plan counts days: Day 1, Day 2. When INOVUES sets the date, blocked days become real dates.

## Files
- `app/engine.py`: scheduling rules. No database. `check()` holds the rules that every saved plan must obey.
- `app/store.py`: saves changes. One change is one revision, all or nothing.
- `app/backup.py`: backups and restore.
- `app/main.py`: web server.
- `app/floor.json`: rooms, bays, panels, map positions and the first plan.
- `web/`: the page (`index.html`, `app.js`) and offline support (`sw.js`).
- `migrations/`: database tables. Tables from the first version of the app stay untouched.

## Rules
- A bay is never split. Panel limits per day: 42, 42, 56, 56, then 65, by week.
- No work in a blocked room. Work that has no possible day waits until the room is released.
- Finished work never moves. A change moves as few rooms as possible and keeps each day close together.
- The crew can take extra rooms when it finishes early, also above the limit.

## Settings (environment variables)
- `DATABASE_URL`: Postgres. Without it the app uses a local SQLite file.
- `INOVUES_KEY`: key of the INOVUES link, 20 characters or more.
- `TEST_COPY=1`: test copy with sample data, a day that you can change, and the page `/showcase/<key>` with all three screens. Never set this on the live app.

- `BACKUP_BUCKET`, `BACKUP_ENDPOINT`, `BACKUP_REGION`, `BACKUP_KEY_ID`, `BACKUP_SECRET`: storage for backups.

## Backups
The app saves a full copy to the storage bucket every day, and 30 minutes after a change. The INOVUES page shows the last one.
If the database is empty at the start, the app restores the newest good backup by itself, with the same private links.
By hand: `python -m app.backup list`, `now`, or `restore KEY --replace`.

## Run and test
```
pip install -r requirements-dev.txt
uvicorn app.main:app --reload
pytest                                                              # SQLite
TEST_PG_URL=postgresql+psycopg://user@localhost/postgres pytest     # Postgres
```
