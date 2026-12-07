"""SOW & CCN Tracker - a small Flask app for tracking Statements of Work,
Contract Change Notes (CCNs) and the resources assigned to them.

Storage is SQLite for now (path set by DATABASE_PATH). Swap to RDS later.
"""
import os
import sqlite3
from datetime import date

from flask import Flask, g, redirect, render_template, request, url_for, abort

DB_PATH = os.environ.get("DATABASE_PATH", "tracker.db")

app = Flask(__name__)


@app.template_filter("money")
def money(v):
    return f"£{v:,.0f}"

SCHEMA = """
CREATE TABLE IF NOT EXISTS sow (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    reference   TEXT NOT NULL UNIQUE,
    title       TEXT NOT NULL,
    start_date  TEXT NOT NULL,
    end_date    TEXT NOT NULL,
    po_number   TEXT,
    value       REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ccn (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    sow_id      INTEGER NOT NULL REFERENCES sow(id) ON DELETE CASCADE,
    reference   TEXT NOT NULL,
    description TEXT,
    start_date  TEXT NOT NULL,
    end_date    TEXT NOT NULL,
    po_number   TEXT,
    value       REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS resource (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    sow_id      INTEGER NOT NULL REFERENCES sow(id) ON DELETE CASCADE,
    ccn_id      INTEGER REFERENCES ccn(id) ON DELETE SET NULL,
    name        TEXT NOT NULL,
    role_title  TEXT NOT NULL,
    day_rate    REAL NOT NULL,
    start_date  TEXT NOT NULL,
    end_date    TEXT NOT NULL
);
"""

# Fictional sample data so the app isn't empty on first run.
SEED_SOWS = [
    ("SOW-001", "Data Platform Discovery", "2026-01-05", "2026-06-30", "PO-40011", 145000),
    ("SOW-002", "Cloud Migration Phase 1", "2026-03-02", "2026-12-18", "PO-40027", 220000),
    ("SOW-003", "Service Desk Transition", "2027-01-11", "2027-07-30", "PO-40102", 98000),
]
SEED_CCNS = [
    (1, "CCN-001", "Extend discovery by 3 months", "2026-07-01", "2026-09-30", "PO-40088", 72000),
    (2, "CCN-002", "Add a second cloud engineer", "2026-06-01", "2026-12-18", "PO-40095", 90000),
]
SEED_RESOURCES = [
    (1, None, "Alex Morgan", "Delivery Manager", 650, "2026-01-05", "2026-06-30"),
    (1, None, "Sam Patel", "Data Engineer", 575, "2026-01-05", "2026-06-30"),
    (1, 1, "Sam Patel", "Data Engineer", 575, "2026-07-01", "2026-09-30"),
    (2, None, "Jordan Lee", "Cloud Engineer", 600, "2026-03-02", "2026-12-18"),
    (2, 2, "Priya Shah", "Cloud Engineer", 600, "2026-06-01", "2026-12-18"),
]


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)
    # Databases from the first version have no value column: add it.
    for table in ("sow", "ccn"):
        cols = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
        if "value" not in cols:
            db.execute(f"ALTER TABLE {table} ADD COLUMN value REAL NOT NULL DEFAULT 0")
    if db.execute("SELECT COUNT(*) FROM sow").fetchone()[0] == 0:
        db.executemany(
            "INSERT INTO sow (reference, title, start_date, end_date, po_number, value) VALUES (?,?,?,?,?,?)",
            SEED_SOWS,
        )
        db.executemany(
            "INSERT INTO ccn (sow_id, reference, description, start_date, end_date, po_number, value) VALUES (?,?,?,?,?,?,?)",
            SEED_CCNS,
        )
        db.executemany(
            "INSERT INTO resource (sow_id, ccn_id, name, role_title, day_rate, start_date, end_date) VALUES (?,?,?,?,?,?,?)",
            SEED_RESOURCES,
        )
    db.commit()
    db.close()


def check_dates(start, end):
    """Return an error message if dates are missing or the wrong way round."""
    try:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        return "Dates must be in YYYY-MM-DD format."
    if e < s:
        return "End date can't be before start date."
    return None


def parse_value(raw):
    """Contract value: blank means 0, otherwise must be a non-negative number."""
    if not raw:
        return 0.0, None
    try:
        v = float(raw)
    except ValueError:
        return None, "Value must be a number."
    if v < 0:
        return None, "Value can't be negative."
    return v, None


def validate_sow(form):
    error = check_dates(form.get("start_date", ""), form.get("end_date", ""))
    if not error and not (form.get("reference", "").strip() and form.get("title", "").strip()):
        error = "Reference and title are required."
    value, value_error = parse_value(form.get("value", ""))
    return value, error or value_error


def sow_status(sow, today):
    if sow["start_date"] > today:
        return "Upcoming"
    if sow["end_date"] < today:
        return "Ended"
    return "Live"


# ---------- Routes ----------

@app.route("/health")
def health():
    """Used by the load balancer health check."""
    get_db().execute("SELECT 1")
    return {"status": "ok"}


@app.route("/")
def index():
    db = get_db()
    today = date.today().isoformat()
    sows = db.execute(
        """SELECT s.*,
                  (SELECT COUNT(*) FROM ccn c WHERE c.sow_id = s.id) AS ccn_count,
                  (SELECT COALESCE(SUM(c.value), 0) FROM ccn c WHERE c.sow_id = s.id) AS ccn_value,
                  (SELECT COUNT(*) FROM resource r WHERE r.sow_id = s.id) AS resource_count
           FROM sow s ORDER BY s.start_date DESC"""
    ).fetchall()
    sows = [dict(s, status=sow_status(s, today)) for s in sows]

    sow_value = sum(s["value"] for s in sows)
    ccn_value = sum(s["ccn_value"] for s in sows)
    stats = {
        "live": sum(s["status"] == "Live" for s in sows),
        "ended": sum(s["status"] == "Ended" for s in sows),
        "upcoming": sum(s["status"] == "Upcoming" for s in sows),
        "total_sows": len(sows),
        "ccns": db.execute("SELECT COUNT(*) FROM ccn").fetchone()[0],
        "sows_with_ccns": sum(s["ccn_count"] > 0 for s in sows),
        "people": db.execute("SELECT COUNT(DISTINCT LOWER(TRIM(name))) FROM resource").fetchone()[0],
        "assignments": db.execute("SELECT COUNT(*) FROM resource").fetchone()[0],
        "sow_value": sow_value,
        "ccn_value": ccn_value,
        "total_value": sow_value + ccn_value,
    }
    return render_template("index.html", sows=sows, stats=stats, today=today)


@app.route("/sow/new", methods=["GET", "POST"])
def new_sow():
    error = None
    form = request.form
    if request.method == "POST":
        value, error = validate_sow(form)
        if not error:
            try:
                db = get_db()
                cur = db.execute(
                    "INSERT INTO sow (reference, title, start_date, end_date, po_number, value) VALUES (?,?,?,?,?,?)",
                    (form["reference"].strip(), form["title"].strip(), form["start_date"], form["end_date"],
                     form.get("po_number", "").strip(), value),
                )
                db.commit()
                return redirect(url_for("sow_detail", sow_id=cur.lastrowid))
            except sqlite3.IntegrityError:
                error = "A SOW with that reference already exists."
    return render_template("sow_form.html", error=error, form=form, heading="New Statement of Work", button="Save SOW")


@app.route("/sow/<int:sow_id>/edit", methods=["GET", "POST"])
def edit_sow(sow_id):
    db = get_db()
    sow = db.execute("SELECT * FROM sow WHERE id = ?", (sow_id,)).fetchone()
    if sow is None:
        abort(404)
    error = None
    form = request.form if request.method == "POST" else sow
    if request.method == "POST":
        value, error = validate_sow(form)
        if not error:
            try:
                db.execute(
                    """UPDATE sow SET reference = ?, title = ?, start_date = ?, end_date = ?, po_number = ?, value = ?
                       WHERE id = ?""",
                    (form["reference"].strip(), form["title"].strip(), form["start_date"], form["end_date"],
                     form.get("po_number", "").strip(), value, sow_id),
                )
                db.commit()
                return redirect(url_for("sow_detail", sow_id=sow_id))
            except sqlite3.IntegrityError:
                error = "Another SOW already uses that reference."
    return render_template("sow_form.html", error=error, form=form, heading=f"Edit {sow['reference']}",
                           button="Save changes", cancel=url_for("sow_detail", sow_id=sow_id))


@app.route("/sow/<int:sow_id>")
def sow_detail(sow_id, error=None):
    db = get_db()
    sow = db.execute("SELECT * FROM sow WHERE id = ?", (sow_id,)).fetchone()
    if sow is None:
        abort(404)
    ccns = db.execute("SELECT * FROM ccn WHERE sow_id = ? ORDER BY start_date", (sow_id,)).fetchall()
    resources = db.execute(
        """SELECT r.*, c.reference AS ccn_reference FROM resource r
           LEFT JOIN ccn c ON c.id = r.ccn_id
           WHERE r.sow_id = ? ORDER BY r.start_date, r.name""",
        (sow_id,),
    ).fetchall()
    total = sow["value"] + sum(c["value"] for c in ccns)
    return render_template("sow.html", sow=sow, ccns=ccns, resources=resources, error=error,
                           status=sow_status(sow, date.today().isoformat()), total=total)


@app.route("/sow/<int:sow_id>/ccn", methods=["POST"])
def add_ccn(sow_id):
    f = request.form
    error = check_dates(f.get("start_date", ""), f.get("end_date", ""))
    if not error and not f.get("reference"):
        error = "CCN reference is required."
    value, value_error = parse_value(f.get("value", ""))
    error = error or value_error
    if error:
        return sow_detail(sow_id, error=error), 400
    db = get_db()
    db.execute(
        "INSERT INTO ccn (sow_id, reference, description, start_date, end_date, po_number, value) VALUES (?,?,?,?,?,?,?)",
        (sow_id, f["reference"], f.get("description"), f["start_date"], f["end_date"], f.get("po_number"), value),
    )
    db.commit()
    return redirect(url_for("sow_detail", sow_id=sow_id))


@app.route("/sow/<int:sow_id>/resource", methods=["POST"])
def add_resource(sow_id):
    f = request.form
    error = check_dates(f.get("start_date", ""), f.get("end_date", ""))
    if not error and not (f.get("name") and f.get("role_title")):
        error = "Name and role title are required."
    if not error:
        try:
            day_rate = float(f.get("day_rate", ""))
        except ValueError:
            error = "Day rate must be a number."
    if error:
        return sow_detail(sow_id, error=error), 400
    db = get_db()
    db.execute(
        "INSERT INTO resource (sow_id, ccn_id, name, role_title, day_rate, start_date, end_date) VALUES (?,?,?,?,?,?,?)",
        (sow_id, f.get("ccn_id") or None, f["name"], f["role_title"], day_rate, f["start_date"], f["end_date"]),
    )
    db.commit()
    return redirect(url_for("sow_detail", sow_id=sow_id))


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
