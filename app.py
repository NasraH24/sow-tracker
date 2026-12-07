import csv
import io
import json
import os
import sqlite3
from datetime import date, timedelta

from flask import Flask, Response, abort, flash, g, redirect, render_template, request, url_for

DB_PATH = os.environ.get("DATABASE_PATH", "tracker.db")
ENDING_SOON_DAYS = 30
GP_TARGET = 30
PROGRAMMES = ["Programme A", "Programme B"]
CCN_TYPES = ["Extension", "Additional resources", "Additional deliverables"]

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev")
app.jinja_env.globals["gp_target"] = GP_TARGET

SCHEMA = """
CREATE TABLE IF NOT EXISTS sow (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    reference  TEXT NOT NULL UNIQUE,
    title      TEXT NOT NULL,
    programme  TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date   TEXT NOT NULL,
    po_number  TEXT,
    value      REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ccn (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    sow_id      INTEGER NOT NULL REFERENCES sow(id) ON DELETE CASCADE,
    reference   TEXT NOT NULL,
    change_type TEXT NOT NULL,
    description TEXT,
    start_date  TEXT NOT NULL,
    end_date    TEXT NOT NULL,
    po_number   TEXT,
    value       REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS resource (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    sow_id     INTEGER NOT NULL REFERENCES sow(id) ON DELETE CASCADE,
    ccn_id     INTEGER REFERENCES ccn(id) ON DELETE SET NULL,
    name       TEXT NOT NULL,
    role_title TEXT NOT NULL,
    day_rate   REAL NOT NULL,
    cost_rate  REAL NOT NULL,
    start_date TEXT NOT NULL,
    end_date   TEXT NOT NULL
);
"""

SOW_FIELDS = ["reference", "title", "programme", "start_date", "end_date", "po_number", "value"]
CCN_FIELDS = ["reference", "change_type", "description", "start_date", "end_date", "po_number", "value"]
RESOURCE_FIELDS = ["name", "role_title", "day_rate", "cost_rate", "start_date", "end_date", "ccn_id"]


def days_from_today(n):
    return (date.today() + timedelta(days=n)).isoformat()


def seed(db):
    with open(os.path.join(os.path.dirname(__file__), "sample_data.json")) as f:
        data = json.load(f)
    d = days_from_today
    db.executemany(
        f"INSERT INTO sow ({', '.join(SOW_FIELDS)}) VALUES (?,?,?,?,?,?,?)",
        [(ref, title, prog, d(start), d(end), po, value) for ref, title, prog, start, end, po, value in data["sows"]],
    )
    db.executemany(
        f"INSERT INTO ccn (sow_id, {', '.join(CCN_FIELDS)}) VALUES (?,?,?,?,?,?,?,?)",
        [(sow, ref, kind, desc, d(start), d(end), po, value) for sow, ref, kind, desc, start, end, po, value in data["ccns"]],
    )
    ccn_ids = {ref: cid for cid, ref in db.execute("SELECT id, reference FROM ccn")}
    db.executemany(
        "INSERT INTO resource (sow_id, ccn_id, name, role_title, day_rate, cost_rate, start_date, end_date) VALUES (?,?,?,?,?,?,?,?)",
        [(sow, ccn_ids.get(ccn), name, role, rate, cost, d(start), d(end))
         for sow, ccn, name, role, rate, cost, start, end in data["resources"]],
    )


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)
    if db.execute("SELECT COUNT(*) FROM sow").fetchone()[0] == 0:
        seed(db)
    db.commit()
    db.close()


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


@app.template_filter("money")
def money(v):
    return f"£{v:,.0f}"


@app.template_filter("pct")
def pct(v):
    return f"{v:.1f}%"


def gp(billed, cost):
    return (billed - cost) / billed * 100 if billed else 0


@app.template_filter("nice")
def nice_date(v):
    d = date.fromisoformat(v)
    return f"{d.day} {d:%b %Y}"


def working_days(start, end):
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    return sum(1 for i in range((e - s).days + 1) if (s + timedelta(days=i)).weekday() < 5)


def status(start, end, active="Live"):
    today = date.today().isoformat()
    if start > today:
        return "Upcoming"
    if end < today:
        return "Ended"
    if end <= days_from_today(ENDING_SOON_DAYS):
        return "Ending soon"
    return active


def resource_rows(sow_id=None):
    sql = """SELECT r.*, s.reference AS sow_reference, s.programme, c.reference AS ccn_reference
             FROM resource r
             JOIN sow s ON s.id = r.sow_id
             LEFT JOIN ccn c ON c.id = r.ccn_id"""
    args = []
    if sow_id is not None:
        sql += " WHERE r.sow_id = ?"
        args.append(sow_id)
    rows = []
    for r in get_db().execute(sql + " ORDER BY r.end_date, r.name", args):
        r = dict(r)
        r["days"] = working_days(r["start_date"], r["end_date"])
        r["billed"] = r["days"] * r["day_rate"]
        r["cost"] = r["days"] * r["cost_rate"]
        r["gp"] = gp(r["billed"], r["cost"])
        r["status"] = status(r["start_date"], r["end_date"], "Active")
        rows.append(r)
    return rows


def sow_rows():
    db = get_db()
    ccns = [dict(c) for c in db.execute("SELECT * FROM ccn")]
    resources = resource_rows()
    rows = []
    for s in db.execute("SELECT * FROM sow ORDER BY start_date DESC"):
        s = dict(s)
        own_ccns = [c for c in ccns if c["sow_id"] == s["id"]]
        own_resources = [r for r in resources if r["sow_id"] == s["id"]]
        s["end"] = max([s["end_date"]] + [c["end_date"] for c in own_ccns])
        s["ccn_count"] = len(own_ccns)
        s["ccn_value"] = sum(c["value"] for c in own_ccns)
        s["total_value"] = s["value"] + s["ccn_value"]
        s["resource_count"] = len({r["name"] for r in own_resources})
        s["billed"] = sum(r["billed"] for r in own_resources)
        s["cost"] = sum(r["cost"] for r in own_resources)
        s["gp"] = gp(s["billed"], s["cost"])
        s["used"] = s["billed"] / s["total_value"] * 100 if s["total_value"] else 0
        s["status"] = status(s["start_date"], s["end"])
        rows.append(s)
    return rows


def get_or_404(table, row_id):
    row = get_db().execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
    if row is None:
        abort(404)
    return row


def clean(form, fields, required, numbers):
    data = {f: form.get(f, "").strip() for f in fields}
    missing = [f.replace("_", " ") for f in required if not data[f]]
    if missing:
        return data, f"Please fill in: {', '.join(missing)}."
    try:
        start, end = date.fromisoformat(data["start_date"]), date.fromisoformat(data["end_date"])
    except ValueError:
        return data, "Dates must be in YYYY-MM-DD format."
    if end < start:
        return data, "End date can't be before start date."
    for number in numbers:
        label = number.replace("_", " ").capitalize()
        try:
            data[number] = float(data[number] or 0)
        except ValueError:
            return data, f"{label} must be a number."
        if data[number] < 0:
            return data, f"{label} can't be negative."
    return data, None


def clean_sow(form):
    data, error = clean(form, SOW_FIELDS, ["reference", "title", "programme", "start_date", "end_date"], ["value"])
    if not error and data["programme"] not in PROGRAMMES:
        error = "Choose a programme."
    return data, error


def clean_ccn(form):
    data, error = clean(form, CCN_FIELDS, ["reference", "change_type", "start_date", "end_date"], ["value"])
    if not error and data["change_type"] not in CCN_TYPES:
        error = "Choose a change type."
    return data, error


def insert(table, data):
    cols = ", ".join(data)
    marks = ", ".join("?" for _ in data)
    return get_db().execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(data.values()))


def update(table, row_id, data):
    sets = ", ".join(f"{c} = ?" for c in data)
    get_db().execute(f"UPDATE {table} SET {sets} WHERE id = ?", [*data.values(), row_id])


def matches(row, q, wanted, programme, keys):
    if programme and row["programme"] != programme:
        return False
    if wanted == "Live" and row["status"] not in ("Live", "Active", "Ending soon"):
        return False
    if wanted and wanted != "Live" and row["status"] != wanted:
        return False
    return not q or any(q in str(row[k] or "").lower() for k in keys)


@app.route("/health")
def health():
    get_db().execute("SELECT 1")
    return {"status": "ok"}


@app.route("/")
def dashboard():
    sows = sow_rows()
    resources = resource_rows()
    live = [s for s in sows if s["status"] in ("Live", "Ending soon")]
    active = [r for r in resources if r["status"] in ("Active", "Ending soon")]
    stats = {
        "total": len(sows),
        "live": len(live),
        "ending": sum(s["status"] == "Ending soon" for s in sows),
        "ended": sum(s["status"] == "Ended" for s in sows),
        "upcoming": sum(s["status"] == "Upcoming" for s in sows),
        "ccns": sum(s["ccn_count"] for s in sows),
        "sows_with_ccns": sum(s["ccn_count"] > 0 for s in sows),
        "people": len({r["name"] for r in resources}),
        "active_people": len({r["name"] for r in active}),
        "sow_value": sum(s["value"] for s in sows),
        "ccn_value": sum(s["ccn_value"] for s in sows),
    }
    stats["total_value"] = stats["sow_value"] + stats["ccn_value"]
    stats["billed"] = sum(s["billed"] for s in sows)
    stats["profit"] = stats["billed"] - sum(s["cost"] for s in sows)
    stats["gp"] = gp(stats["billed"], stats["billed"] - stats["profit"])
    programmes = []
    for name in PROGRAMMES:
        own = [s for s in sows if s["programme"] == name]
        programmes.append({
            "name": name,
            "sows": len(own),
            "live": sum(s in live for s in own),
            "ccns": sum(s["ccn_count"] for s in own),
            "people": len({r["name"] for r in active if r["programme"] == name}),
            "value": sum(s["total_value"] for s in own),
            "gp": gp(sum(s["billed"] for s in own), sum(s["cost"] for s in own)),
        })
    live.sort(key=lambda s: s["total_value"], reverse=True)
    leaving = [r for r in resources if r["status"] == "Ending soon"]
    return render_template(
        "dashboard.html",
        s=stats,
        programmes=programmes,
        top_live=live[:8],
        max_value=max([s["total_value"] for s in live] + [1]),
        ending_sows=[s for s in sows if s["status"] == "Ending soon"],
        leaving=leaving[:6],
        leaving_count=len(leaving),
        low_gp=sorted([s for s in sows if s["gp"] < GP_TARGET and s["status"] != "Ended"], key=lambda s: s["gp"]),
        today=date.today().isoformat(),
        soon_days=ENDING_SOON_DAYS,
    )


@app.route("/sows")
def sows():
    q = request.args.get("q", "").strip().lower()
    wanted = request.args.get("status", "")
    programme = request.args.get("programme", "")
    rows = [s for s in sow_rows() if matches(s, q, wanted, programme, ["reference", "title", "po_number"])]
    return render_template("sows.html", sows=rows, q=q, wanted=wanted, programme=programme, programmes=PROGRAMMES)


@app.route("/sow/new", methods=["GET", "POST"])
def new_sow():
    data, error = {}, None
    if request.method == "POST":
        data, error = clean_sow(request.form)
        if not error:
            try:
                cur = insert("sow", data)
                get_db().commit()
                flash(f"{data['reference']} created.")
                return redirect(url_for("sow_detail", sow_id=cur.lastrowid))
            except sqlite3.IntegrityError:
                error = "A SOW with that reference already exists."
    return render_template("sow_form.html", form=data, error=error, heading="New Statement of Work", programmes=PROGRAMMES)


@app.route("/sow/<int:sow_id>")
def sow_detail(sow_id):
    get_or_404("sow", sow_id)
    sow = next(s for s in sow_rows() if s["id"] == sow_id)
    ccns = get_db().execute("SELECT * FROM ccn WHERE sow_id = ? ORDER BY start_date", (sow_id,)).fetchall()
    return render_template("sow.html", sow=sow, ccns=ccns, resources=resource_rows(sow_id))


@app.route("/sow/<int:sow_id>/edit", methods=["GET", "POST"])
def edit_sow(sow_id):
    data, error = dict(get_or_404("sow", sow_id)), None
    if request.method == "POST":
        data, error = clean_sow(request.form)
        if not error:
            try:
                update("sow", sow_id, data)
                get_db().commit()
                flash(f"{data['reference']} updated.")
                return redirect(url_for("sow_detail", sow_id=sow_id))
            except sqlite3.IntegrityError:
                error = "Another SOW already uses that reference."
    return render_template("sow_form.html", form=data, error=error, heading="Edit Statement of Work",
                           programmes=PROGRAMMES, cancel=url_for("sow_detail", sow_id=sow_id))


@app.route("/sow/<int:sow_id>/delete", methods=["POST"])
def delete_sow(sow_id):
    sow = get_or_404("sow", sow_id)
    get_db().execute("DELETE FROM sow WHERE id = ?", (sow_id,))
    get_db().commit()
    flash(f"{sow['reference']} deleted, along with its CCNs and resources.")
    return redirect(url_for("sows"))


@app.route("/sow/<int:sow_id>/ccn", methods=["GET", "POST"])
def new_ccn(sow_id):
    sow = get_or_404("sow", sow_id)
    data, error = {}, None
    if request.method == "POST":
        data, error = clean_ccn(request.form)
        if not error:
            insert("ccn", {"sow_id": sow_id, **data})
            get_db().commit()
            flash(f"{data['reference']} added to {sow['reference']}.")
            return redirect(url_for("sow_detail", sow_id=sow_id))
    return render_template("ccn_form.html", form=data, error=error, sow=sow, types=CCN_TYPES,
                           heading=f"New CCN for {sow['reference']}")


@app.route("/ccn/<int:ccn_id>/edit", methods=["GET", "POST"])
def edit_ccn(ccn_id):
    data, error = dict(get_or_404("ccn", ccn_id)), None
    sow = get_or_404("sow", data["sow_id"])
    if request.method == "POST":
        data, error = clean_ccn(request.form)
        if not error:
            update("ccn", ccn_id, data)
            get_db().commit()
            flash(f"{data['reference']} updated.")
            return redirect(url_for("sow_detail", sow_id=sow["id"]))
    return render_template("ccn_form.html", form=data, error=error, sow=sow, types=CCN_TYPES, heading="Edit CCN")


@app.route("/ccn/<int:ccn_id>/delete", methods=["POST"])
def delete_ccn(ccn_id):
    ccn = get_or_404("ccn", ccn_id)
    get_db().execute("DELETE FROM ccn WHERE id = ?", (ccn_id,))
    get_db().commit()
    flash(f"{ccn['reference']} deleted. Its resources now sit under the original SOW.")
    return redirect(url_for("sow_detail", sow_id=ccn["sow_id"]))


def resource_form(sow, data, error, heading):
    ccns = get_db().execute("SELECT id, reference FROM ccn WHERE sow_id = ? ORDER BY reference", (sow["id"],)).fetchall()
    return render_template("resource_form.html", form=data, error=error, sow=sow, ccns=ccns, heading=heading)


def clean_resource(form, sow_id):
    data, error = clean(form, RESOURCE_FIELDS, ["name", "role_title", "day_rate", "cost_rate", "start_date", "end_date"],
                        ["day_rate", "cost_rate"])
    data["ccn_id"] = data["ccn_id"] or None
    if not error and data["ccn_id"]:
        owner = get_db().execute("SELECT sow_id FROM ccn WHERE id = ?", (data["ccn_id"],)).fetchone()
        if owner is None or owner["sow_id"] != sow_id:
            error = "That CCN doesn't belong to this SOW."
    return data, error


@app.route("/sow/<int:sow_id>/resource", methods=["GET", "POST"])
def new_resource(sow_id):
    sow = get_or_404("sow", sow_id)
    data, error = {}, None
    if request.method == "POST":
        data, error = clean_resource(request.form, sow_id)
        if not error:
            insert("resource", {"sow_id": sow_id, **data})
            get_db().commit()
            flash(f"{data['name']} added to {sow['reference']}.")
            return redirect(url_for("sow_detail", sow_id=sow_id))
    return resource_form(sow, data, error, f"Add resource to {sow['reference']}")


@app.route("/resource/<int:resource_id>/edit", methods=["GET", "POST"])
def edit_resource(resource_id):
    data, error = dict(get_or_404("resource", resource_id)), None
    sow = get_or_404("sow", data["sow_id"])
    if request.method == "POST":
        data, error = clean_resource(request.form, sow["id"])
        if not error:
            update("resource", resource_id, data)
            get_db().commit()
            flash(f"{data['name']} updated.")
            return redirect(url_for("sow_detail", sow_id=sow["id"]))
    return resource_form(sow, data, error, "Edit resource")


@app.route("/resource/<int:resource_id>/delete", methods=["POST"])
def delete_resource(resource_id):
    r = get_or_404("resource", resource_id)
    get_db().execute("DELETE FROM resource WHERE id = ?", (resource_id,))
    get_db().commit()
    flash(f"{r['name']} removed.")
    return redirect(url_for("sow_detail", sow_id=r["sow_id"]))


@app.route("/resources")
def resources():
    q = request.args.get("q", "").strip().lower()
    wanted = request.args.get("status", "")
    programme = request.args.get("programme", "")
    rows = [r for r in resource_rows() if matches(r, q, wanted, programme, ["name", "role_title", "sow_reference", "ccn_reference"])]
    return render_template("resources.html", resources=rows, q=q, wanted=wanted, programme=programme, programmes=PROGRAMMES)


@app.route("/resources.csv")
def resources_csv():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Name", "Role title", "Programme", "SOW", "CCN", "Day rate", "Cost rate", "Start date", "End date",
                     "Status", "Billed value", "Cost", "GP%"])
    for r in resource_rows():
        writer.writerow([r["name"], r["role_title"], r["programme"], r["sow_reference"], r["ccn_reference"] or "",
                         r["day_rate"], r["cost_rate"], r["start_date"], r["end_date"], r["status"],
                         r["billed"], r["cost"], round(r["gp"], 1)])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=resources.csv"})


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
