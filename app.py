import heapq
import os
import sqlite3
from datetime import datetime
from flask import Flask, g, redirect, render_template, request, url_for

app = Flask(__name__)
DATABASE = os.path.join(os.path.dirname(__file__), "agrilink.db")

COLD_STORAGE_HUBS = [
    {"name": "Guntur Agro Cold Hub", "district": "Guntur", "capacity_kg": 4500, "rate_hint": "₹1.20/kg/day"},
    {"name": "Kurnool FreshVault", "district": "Kurnool", "capacity_kg": 3200, "rate_hint": "₹1.10/kg/day"},
    {"name": "Vijayawada FPO Chiller", "district": "Krishna", "capacity_kg": 2800, "rate_hint": "₹1.35/kg/day"},
]

GRADE_B_BUYERS = [
    {"name": "Deccan Pulp & Sauce Co.", "crop_focus": "Tomato", "offer_hint": "₹9–12/kg (Grade-B)"},
    {"name": "Rayalaseema Dehydrators", "crop_focus": "Onion", "offer_hint": "₹11–14/kg (Grade-B)"},
    {"name": "Coastal Nectar Processors", "crop_focus": "Mango", "offer_hint": "₹18–24/kg (Grade-B)"},
]

REFERENCE_MANDI_PRICES = {
    "Tomato": 18,
    "Onion": 22,
    "Mango": 42,
    "Banana": 20,
    "Okra": 26,
}

STATUS_FLOW = ["Listed", "Matched", "In Transit", "Delivered"]


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            farmer_name TEXT NOT NULL,
            crop TEXT NOT NULL,
            quantity_kg REAL NOT NULL,
            grade TEXT NOT NULL,
            location TEXT NOT NULL,
            shelf_life_days INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'Listed',
            recommendation TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    count = db.execute("SELECT COUNT(*) AS c FROM lots").fetchone()["c"]
    if count == 0:
        seeds = [
            ("Ramesh FPO", "Tomato", 650, "Grade-B", "Madanapalle", 2, "Listed"),
            ("Lakshmi Cluster", "Mango", 900, "Grade-A", "Nuzvid", 5, "Matched"),
            ("Suresh Growers", "Onion", 1200, "Grade-B", "Kurnool", 7, "Listed"),
        ]
        for farmer, crop, qty, grade, loc, days, status in seeds:
            rec = compute_recommendation(crop, grade, days, loc)
            db.execute(
                """
                INSERT INTO lots (farmer_name, crop, quantity_kg, grade, location, shelf_life_days, status, recommendation, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (farmer, crop, qty, grade, loc, days, status, rec, datetime.utcnow().isoformat()),
            )
    db.commit()


def compute_recommendation(crop, grade, shelf_life_days, location):
    if grade == "Grade-B" or shelf_life_days <= 2:
        buyer = next((b for b in GRADE_B_BUYERS if b["crop_focus"].lower() == crop.lower()), None)
        if buyer:
            return f"Grade-B Lane -> {buyer['name']} ({buyer['offer_hint']})"
        return "Grade-B Lane -> Local Processor / Bulk Kitchen Match"
    hub = COLD_STORAGE_HUBS[len(location) % len(COLD_STORAGE_HUBS)]
    return f"Cold Storage Route -> {hub['name']} ({hub['rate_hint']})"


def prioritize_lots(rows):
    heap = []
    for row in rows:
        grade_penalty = 0 if row["grade"] == "Grade-B" else 1
        urgency_key = (row["shelf_life_days"], grade_penalty, -row["quantity_kg"], row["id"])
        heapq.heappush(heap, (urgency_key, dict(row)))
    ordered = []
    while heap:
        _, item = heapq.heappop(heap)
        item["ref_price"] = REFERENCE_MANDI_PRICES.get(item["crop"], 20)
        item["urgency_label"] = (
            "CRITICAL" if item["shelf_life_days"] <= 2 else "MODERATE" if item["shelf_life_days"] <= 5 else "NORMAL"
        )
        ordered.append(item)
    return ordered


@app.before_request
def ensure_db():
    init_db()


@app.route("/", methods=["GET", "POST"])
def index():
    db = get_db()
    if request.method == "POST":
        farmer_name = request.form["farmer_name"].strip() or "Solo Farmer"
        crop = request.form["crop"].strip()
        quantity_kg = float(request.form["quantity_kg"])
        grade = request.form["grade"]
        location = request.form["location"].strip() or "Andhra Pradesh"
        shelf_life_days = int(request.form["shelf_life_days"])
        rec = compute_recommendation(crop, grade, shelf_life_days, location)

        db.execute(
            """
            INSERT INTO lots (farmer_name, crop, quantity_kg, grade, location, shelf_life_days, status, recommendation, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'Listed', ?, ?)
            """,
            (farmer_name, crop, quantity_kg, grade, location, shelf_life_days, rec, datetime.utcnow().isoformat()),
        )
        db.commit()
        return redirect(url_for("index"))

    rows = db.execute("SELECT * FROM lots").fetchall()
    lots = prioritize_lots(rows)
    total_kg = sum(item["quantity_kg"] for item in lots)
    critical_count = sum(1 for item in lots if item["shelf_life_days"] <= 2)

    return render_template(
        "index.html",
        lots=lots,
        total_kg=total_kg,
        critical_count=critical_count,
        hubs=COLD_STORAGE_HUBS,
        buyers=GRADE_B_BUYERS,
        statuses=STATUS_FLOW,
    )


@app.post("/lots/<int:lot_id>/advance")
def advance_status(lot_id):
    db = get_db()
    row = db.execute("SELECT status FROM lots WHERE id = ?", (lot_id,)).fetchone()
    if row:
        idx = STATUS_FLOW.index(row["status"]) if row["status"] in STATUS_FLOW else 0
        next_status = STATUS_FLOW[min(idx + 1, len(STATUS_FLOW) - 1)]
        db.execute("UPDATE lots SET status = ? WHERE id = ?", (next_status, lot_id))
        db.commit()
    return redirect(url_for("index"))


@app.get("/health")
def health():
    return {"status": "ok", "project": "AgriLink Smart"}


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
