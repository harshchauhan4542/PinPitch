"""SQLite storage for leads, searches, API usage and the do-not-contact list."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

from .settings import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    place_id TEXT UNIQUE,
    name TEXT NOT NULL,
    phone TEXT,
    phone_digits TEXT,
    likely_mobile INTEGER,
    address TEXT,
    category TEXT,
    maps_url TEXT,
    website TEXT,
    rating REAL,
    reviews INTEGER,
    site_type TEXT,
    issues TEXT DEFAULT '[]',
    tech_notes TEXT DEFAULT '[]',
    platform TEXT,
    speed_score INTEGER,
    priority INTEGER DEFAULT 0,
    message TEXT DEFAULT '',
    message_source TEXT DEFAULT '',
    followup_message TEXT DEFAULT '',
    status TEXT DEFAULT 'new',
    notes TEXT DEFAULT '',
    search_id INTEGER,
    created_at TEXT,
    updated_at TEXT,
    sent_at TEXT,
    followup_at TEXT,
    replied_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status);
CREATE INDEX IF NOT EXISTS idx_leads_phone ON leads(phone_digits);

CREATE TABLE IF NOT EXISTS searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT,
    areas TEXT DEFAULT '[]',
    wanted INTEGER,
    status TEXT DEFAULT 'queued',
    stage TEXT DEFAULT '',
    found INTEGER DEFAULT 0,
    new_leads INTEGER DEFAULT 0,
    duplicates INTEGER DEFAULT 0,
    skipped INTEGER DEFAULT 0,
    places_calls INTEGER DEFAULT 0,
    done INTEGER DEFAULT 0,
    total INTEGER DEFAULT 0,
    log TEXT DEFAULT '[]',
    error TEXT DEFAULT '',
    created_at TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS api_usage (
    period TEXT,
    api TEXT,
    count INTEGER DEFAULT 0,
    PRIMARY KEY (period, api)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER,
    kind TEXT,
    at TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_at ON events(at);

CREATE TABLE IF NOT EXISTS do_not_contact (
    phone_digits TEXT PRIMARY KEY,
    name TEXT,
    created_at TEXT
);
"""

JSON_FIELDS = ("issues", "tech_notes")
STATUSES = ("new", "sent", "followed_up", "replied", "won", "no", "skipped")


def now():
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


MIGRATIONS = [
    ("leads", "lat", "REAL"),
    ("leads", "lng", "REAL"),
    ("leads", "reply_text", "TEXT DEFAULT ''"),
    ("leads", "distance_km", "REAL"),
    ("searches", "center_lat", "REAL"),
    ("searches", "center_lng", "REAL"),
    ("searches", "radius_km", "REAL"),
    ("searches", "pincode", "TEXT DEFAULT ''"),
    ("searches", "place_label", "TEXT DEFAULT ''"),
    ("searches", "outside", "INTEGER DEFAULT 0"),
]


def init():
    with connect() as conn:
        conn.executescript(SCHEMA)
        for table, col, kind in MIGRATIONS:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")


def _lead_dict(row):
    if row is None:
        return None
    d = dict(row)
    for f in JSON_FIELDS:
        try:
            d[f] = json.loads(d.get(f) or "[]")
        except ValueError:
            d[f] = []
    return d


# ---------- leads ----------

def lead_exists(place_id):
    with connect() as conn:
        return conn.execute("SELECT 1 FROM leads WHERE place_id=?", (place_id,)).fetchone() is not None


def insert_lead(lead):
    lead = dict(lead)
    for f in JSON_FIELDS:
        if f in lead and not isinstance(lead[f], str):
            lead[f] = json.dumps(lead[f], ensure_ascii=False)
    lead.setdefault("created_at", now())
    lead["updated_at"] = now()
    cols = ", ".join(lead.keys())
    marks = ", ".join("?" for _ in lead)
    with connect() as conn:
        cur = conn.execute(f"INSERT OR IGNORE INTO leads ({cols}) VALUES ({marks})", tuple(lead.values()))
        return cur.lastrowid if cur.rowcount else None


def update_lead(lead_id, **fields):
    if not fields:
        return get_lead(lead_id)
    for f in JSON_FIELDS:
        if f in fields and not isinstance(fields[f], str):
            fields[f] = json.dumps(fields[f], ensure_ascii=False)
    fields["updated_at"] = now()
    sets = ", ".join(f"{k}=?" for k in fields)
    with connect() as conn:
        conn.execute(f"UPDATE leads SET {sets} WHERE id=?", (*fields.values(), lead_id))
    return get_lead(lead_id)


def get_lead(lead_id):
    with connect() as conn:
        return _lead_dict(conn.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone())


def delete_lead(lead_id):
    with connect() as conn:
        conn.execute("DELETE FROM leads WHERE id=?", (lead_id,))
        conn.execute("DELETE FROM events WHERE lead_id=?", (lead_id,))


SORTS = {
    "priority": "priority DESC, reviews DESC",
    "newest": "id DESC",
    "name": "name COLLATE NOCASE ASC",
    "reviews": "reviews DESC",
    "updated": "updated_at DESC",
}


def list_leads(status=None, site_type=None, q=None, search_id=None, sort="priority", limit=2000):
    where, args = [], []
    if status:
        statuses = status.split(",")
        where.append(f"status IN ({','.join('?' for _ in statuses)})")
        args += statuses
    if site_type:
        types = site_type.split(",")
        where.append(f"site_type IN ({','.join('?' for _ in types)})")
        args += types
    if search_id:
        where.append("search_id=?")
        args.append(int(search_id))
    if q:
        where.append("(name LIKE ? OR address LIKE ? OR category LIKE ? OR phone LIKE ? OR reply_text LIKE ? OR notes LIKE ?)")
        args += [f"%{q}%"] * 6
    sql = "SELECT * FROM leads"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY {SORTS.get(sort, SORTS['priority'])} LIMIT ?"
    args.append(limit)
    with connect() as conn:
        return [_lead_dict(r) for r in conn.execute(sql, args).fetchall()]


def counts():
    with connect() as conn:
        by_status = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) n FROM leads GROUP BY status")}
        by_type = {r["site_type"] or "unknown": r["n"] for r in conn.execute("SELECT site_type, COUNT(*) n FROM leads GROUP BY site_type")}
        total = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    return {"total": total, "status": by_status, "type": by_type}


def queue(limit=200):
    """Leads that are ready to message for the first time, best first."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM leads WHERE status='new' AND message != '' AND phone_digits != '' "
            "ORDER BY COALESCE(likely_mobile, 1) DESC, priority DESC, reviews DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_lead_dict(r) for r in rows]


def followups_due(after_days):
    cutoff = (datetime.now() - timedelta(days=after_days)).isoformat(timespec="seconds")
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM leads WHERE status='sent' AND sent_at IS NOT NULL AND sent_at <= ? ORDER BY sent_at ASC",
            (cutoff,),
        ).fetchall()
    return [_lead_dict(r) for r in rows]


# ---------- events / daily counts ----------

def add_event(lead_id, kind):
    with connect() as conn:
        conn.execute("INSERT INTO events (lead_id, kind, at) VALUES (?,?,?)", (lead_id, kind, now()))


def remove_last_event(lead_id, kind):
    with connect() as conn:
        conn.execute(
            "DELETE FROM events WHERE id = (SELECT id FROM events WHERE lead_id=? AND kind=? ORDER BY id DESC LIMIT 1)",
            (lead_id, kind),
        )


def sent_today():
    today = datetime.now().strftime("%Y-%m-%d")
    with connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM events WHERE kind IN ('sent','followed_up') AND at LIKE ?", (today + "%",)
        ).fetchone()[0]


def sent_by_day(days=14):
    start = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    with connect() as conn:
        rows = conn.execute(
            "SELECT substr(at,1,10) d, kind, COUNT(*) n FROM events WHERE at >= ? GROUP BY d, kind", (start,)
        ).fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["d"], {})[r["kind"]] = r["n"]
    return out


# ---------- API usage ----------

def bump_usage(api, n=1):
    month = datetime.now().strftime("%Y-%m")
    day = datetime.now().strftime("%Y-%m-%d")
    with connect() as conn:
        for period in (month, day):
            conn.execute(
                "INSERT INTO api_usage (period, api, count) VALUES (?,?,?) "
                "ON CONFLICT(period, api) DO UPDATE SET count = count + excluded.count",
                (period, api, n),
            )


def usage(api, period):
    with connect() as conn:
        row = conn.execute("SELECT count FROM api_usage WHERE period=? AND api=?", (period, api)).fetchone()
    return row[0] if row else 0


def usage_summary():
    month = datetime.now().strftime("%Y-%m")
    day = datetime.now().strftime("%Y-%m-%d")
    return {
        "places_month": usage("places", month),
        "places_today": usage("places", day),
        "gemini_today": usage("gemini", day),
        "gemini_month": usage("gemini", month),
        "pagespeed_today": usage("pagespeed", day),
    }


# ---------- do-not-contact ----------

def add_dnc(phone_digits, name=""):
    if not phone_digits:
        return
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO do_not_contact (phone_digits, name, created_at) VALUES (?,?,?)",
            (phone_digits, name, now()),
        )


def remove_dnc(phone_digits):
    with connect() as conn:
        conn.execute("DELETE FROM do_not_contact WHERE phone_digits=?", (phone_digits,))


def is_dnc(phone_digits):
    if not phone_digits:
        return False
    with connect() as conn:
        return conn.execute("SELECT 1 FROM do_not_contact WHERE phone_digits=?", (phone_digits,)).fetchone() is not None


def phone_known(phone_digits):
    """True if a lead with this phone already exists (same business listed twice)."""
    if not phone_digits:
        return False
    with connect() as conn:
        return conn.execute("SELECT 1 FROM leads WHERE phone_digits=?", (phone_digits,)).fetchone() is not None


# ---------- searches ----------

def create_search(category, areas, wanted, center=None, radius_km=None, pincode="", place_label=""):
    lat, lng = center if center else (None, None)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO searches (category, areas, wanted, status, created_at, center_lat, center_lng, radius_km, "
            "pincode, place_label) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (category, json.dumps(areas, ensure_ascii=False), wanted, "queued", now(), lat, lng, radius_km,
             pincode or "", place_label or ""),
        )
        return cur.lastrowid


def delete_search(search_id, with_leads=False):
    with connect() as conn:
        if with_leads:
            conn.execute("DELETE FROM events WHERE lead_id IN (SELECT id FROM leads WHERE search_id=?)", (search_id,))
            conn.execute("DELETE FROM leads WHERE search_id=?", (search_id,))
        else:
            conn.execute("UPDATE leads SET search_id=NULL WHERE search_id=?", (search_id,))
        conn.execute("DELETE FROM searches WHERE id=?", (search_id,))


def search_stats():
    """Per-search outcome counts for the History page."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT search_id, COUNT(*) total, "
            "SUM(status IN ('sent','followed_up','replied','won','no')) contacted, "
            "SUM(status IN ('replied','won')) replied, SUM(status='won') won, SUM(status='no') declined, "
            "SUM(site_type IN ('none','social','broken')) no_site "
            "FROM leads WHERE search_id IS NOT NULL GROUP BY search_id"
        ).fetchall()
    return {r["search_id"]: dict(r) for r in rows}


def backup_to(path):
    """Consistent copy of the live database (safe while the app is running)."""
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(path)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()


def restore_from(path):
    src = sqlite3.connect(path)
    try:
        tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"leads", "searches"} <= tables:
            raise ValueError("This file isn't an Outreach Engine backup.")
        dst = sqlite3.connect(DB_PATH)
        with dst:
            src.backup(dst)
        dst.close()
    finally:
        src.close()
    init()


def update_search(search_id, **fields):
    if "log" in fields and not isinstance(fields["log"], str):
        fields["log"] = json.dumps(fields["log"][-80:], ensure_ascii=False)
    sets = ", ".join(f"{k}=?" for k in fields)
    with connect() as conn:
        conn.execute(f"UPDATE searches SET {sets} WHERE id=?", (*fields.values(), search_id))


def _search_dict(row):
    if row is None:
        return None
    d = dict(row)
    for f in ("areas", "log"):
        try:
            d[f] = json.loads(d.get(f) or "[]")
        except ValueError:
            d[f] = []
    return d


def get_search(search_id):
    with connect() as conn:
        return _search_dict(conn.execute("SELECT * FROM searches WHERE id=?", (search_id,)).fetchone())


def list_searches(limit=30):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM searches ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_search_dict(r) for r in rows]


def mark_stale_searches():
    """Searches left 'running' by a crash or closed terminal are marked as stopped."""
    with connect() as conn:
        conn.execute(
            "UPDATE searches SET status='stopped', stage='Stopped when the app closed' WHERE status IN ('queued','running')"
        )
