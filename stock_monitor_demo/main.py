from flask import (
    Flask,
    render_template,
    request,
    jsonify,
    redirect,
    url_for,
    session
)

from openpyxl import load_workbook
from pathlib import Path
from threading import Lock
from datetime import datetime
import math
from uuid import uuid4
from openpyxl import Workbook

# ==========================================
# Flask Application
# ==========================================

app = Flask(__name__)
app.secret_key = "hotel_buffet_secret_key"


# ==========================================
# Demo Accounts
# ==========================================

USERS = {
    "chef01": {
        "password": "chef123",
        "role": "chef"
    },
    "manager01": {
        "password": "manager123",
        "role": "manager"
    }
}


# ==========================================
# Excel Settings
# ==========================================

EXCEL_FILE = Path(__file__).with_name("商品管理.xlsx")

lock = Lock()


# ==========================================
# Sensor Data Storage
# ==========================================

latest_weights = {}
alerts = {}


# ==========================================
# Load Product Data from Excel
# ==========================================

def load_products():
    """
    Read product information from Excel.
    The first row contains column names.
    """

    if not EXCEL_FILE.exists():
        raise FileNotFoundError(
            f"Excel file not found: {EXCEL_FILE}"
        )

    wb = load_workbook(EXCEL_FILE, data_only=True)
    ws = wb.active

    headers = [cell.value for cell in ws[1]]

    required = [
        "sensor_id",
        "商品名",
        "型番",
        "価格",
        "通知閾値_g"
    ]

    missing = [
        name for name in required
        if name not in headers
    ]

    if missing:
        raise ValueError(
            "Missing Excel columns: " + ", ".join(missing)
        )

    products = []

    for row in ws.iter_rows(min_row=2, values_only=True):

        record = dict(zip(headers, row))

        if record.get("sensor_id") is None:
            continue

        sid = str(record["sensor_id"])

        products.append({
            "sensor_id": sid,
            "name": str(record.get("商品名") or ""),
            "model": str(record.get("型番") or ""),
            "price": record.get("価格") or 0,
            "threshold": float(
                record.get("通知閾値_g") or 0
            )
        })

    wb.close()

    return products


# ==========================================
# Login Page
# ==========================================

@app.get("/")
def login_page():

    return render_template("login.html")


# ==========================================
# Login
# ==========================================

@app.post("/login")
def login():

    user_id = request.form.get("user_id")
    password = request.form.get("password")

    user = USERS.get(user_id)

    if user and user["password"] == password:

        session["user_id"] = user_id
        session["role"] = user["role"]

        if user["role"] == "chef":
            return redirect(url_for("index"))

        elif user["role"] == "manager":
            return redirect(url_for("manager"))

    return render_template(
        "login.html",
        error="IDまたはパスワードが違います。"
    )


# ==========================================
# Logout
# ==========================================

@app.get("/logout")
def logout():

    session.clear()

    return redirect(url_for("login_page"))


# ==========================================
# Chef Dashboard
# ==========================================

@app.get("/kitchen")
def index():

    if session.get("role") != "chef":
        return redirect(url_for("login_page"))

    try:
        products = load_products()
        error = None

    except Exception as e:
        products = []
        error = str(e)

    rows = []

    with lock:

        for p in products:

            sid = p["sensor_id"]

            weight = latest_weights.get(sid)

            rows.append({
                **p,
                "weight": weight,
                "alert": alerts.get(sid, False),
                "updated": (
                    datetime.now().strftime("%H:%M:%S")
                    if weight is not None
                    else "未受信"
                )
            })

    return render_template(
        "index.html",
        rows=rows,
        error=error
    )


# ==========================================
# Manager Dashboard
# ==========================================

@app.get("/manager")
def manager():

    if session.get("role") != "manager":
        return redirect(url_for("login_page"))

    return render_template("manager.html")


# ==========================================
# Receive Sensor Weight from Raspberry Pi
# ==========================================

@app.post("/api/weight")
def receive_weight():

    """
    Raspberry Pi sends JSON:

    {
        "sensor_id": "S01",
        "weight_g": 123.4
    }
    """

    data = request.get_json(silent=True) or {}

    if "sensor_id" not in data or "weight_g" not in data:

        return jsonify({
            "ok": False,
            "error": "sensor_id and weight_g are required"
        }), 400

    sid = str(data["sensor_id"])

    try:
        weight = float(data["weight_g"])

    except (TypeError, ValueError):

        return jsonify({
            "ok": False,
            "error": "weight_g must be a number"
        }), 400

    try:
        products = {
            p["sensor_id"]: p
            for p in load_products()
        }

    except Exception as e:

        return jsonify({
            "ok": False,
            "error": str(e)
        }), 500

    if sid not in products:

        return jsonify({
            "ok": False,
            "error": f"Unknown sensor_id: {sid}"
        }), 404

    threshold = products[sid]["threshold"]

    with lock:

        latest_weights[sid] = weight

        if weight <= threshold:
            alerts[sid] = True
        else:
            alerts[sid] = False

    return jsonify({
        "ok": True,
        "sensor_id": sid,
        "weight_g": weight,
        "threshold": threshold,
        "alert": alerts.get(sid, False)
    })


# ==========================================
# Reset Alert
# ==========================================

@app.post("/api/reset/<sensor_id>")
def reset_alert(sensor_id):

    with lock:

        alerts[sensor_id] = False

    return jsonify({
        "ok": True,
        "sensor_id": sensor_id,
        "message": "Alert reset successfully"
    })


# ==========================================
# Get Current Sensor Status
# ==========================================

@app.get("/api/status")
def status():

    try:
        products = load_products()

    except Exception as e:

        return jsonify({
            "error": str(e)
        }), 500

    result = []

    with lock:

        for p in products:

            sid = p["sensor_id"]

            result.append({
                **p,
                "weight": latest_weights.get(sid),
                "alert": alerts.get(sid, False)
            })

    return jsonify(result)


# ==========================================
# Sensor & Food Assignment
# ==========================================

@app.post("/api/assignment")
def update_assignment():

    # Only Chef can change assignments
    if session.get("role") != "chef":
        return jsonify({
            "ok": False,
            "error": "Unauthorized"
        }), 403

    data = request.get_json(silent=True) or {}

    sensor_id = str(
        data.get("sensor_id", "")
    ).strip()

    food_name = str(
        data.get("food_name", "")
    ).strip()

    if not sensor_id or not food_name:
        return jsonify({
            "ok": False,
            "error": "Sensor ID and food name are required"
        }), 400

    if len(food_name) > 100:
        return jsonify({
            "ok": False,
            "error": "Food name is too long"
        }), 400

    if not EXCEL_FILE.exists():
        return jsonify({
            "ok": False,
            "error": "Excel file not found"
        }), 500

    # Protect Excel writing and sensor state
    with lock:

        wb = None

        try:
            wb = load_workbook(EXCEL_FILE)
            ws = wb.active

            headers = [
                cell.value for cell in ws[1]
            ]

            if (
                "sensor_id" not in headers or
                "商品名" not in headers
            ):
                raise ValueError(
                    "Required Excel columns are missing"
                )

            sensor_col = headers.index("sensor_id") + 1
            food_col = headers.index("商品名") + 1

            target_row = None

            for row_num in range(2, ws.max_row + 1):

                value = ws.cell(
                    row=row_num,
                    column=sensor_col
                ).value

                if (
                    value is not None and
                    str(value).strip() == sensor_id
                ):
                    target_row = row_num
                    break

            if target_row is None:
                return jsonify({
                    "ok": False,
                    "error": "Sensor not found"
                }), 404

            # Update food name
            ws.cell(
                row=target_row,
                column=food_col
            ).value = food_name

            wb.save(EXCEL_FILE)

            # Old reading must not be reused
            latest_weights.pop(sensor_id, None)
            alerts.pop(sensor_id, None)

        except Exception as e:
            return jsonify({
                "ok": False,
                "error": str(e)
            }), 500

        finally:
            if wb is not None:
                wb.close()

    return jsonify({
        "ok": True,
        "sensor_id": sensor_id,
        "food_name": food_name,
        "message": "Assignment updated successfully"
    })


# ==========================================
# Food Catalog (Excel Database)
# ==========================================

FOOD_FILE = Path(__file__).with_name("food_catalog.xlsx")


def read_food_catalog():
    if not FOOD_FILE.exists():
        return []

    wb = load_workbook(FOOD_FILE, data_only=True)

    try:
        ws = wb.active
        foods = []

        for row in ws.iter_rows(
            min_row=2,
            values_only=True
        ):
            if not row[0]:
                continue

            foods.append({
                "id": str(row[0]),
                "name": str(row[1] or ""),
                "fullWeight": float(row[2] or 0)
            })

        return foods

    finally:
        wb.close()


def write_food_catalog(foods):
    wb = Workbook()
    ws = wb.active

    ws.title = "Foods"
    ws.append(["id", "food_name", "initial_weight_kg"])

    for food in foods:
        ws.append([
            food["id"],
            food["name"],
            food["fullWeight"]
        ])

    try:
        wb.save(FOOD_FILE)
    finally:
        wb.close()


def validate_food(data):
    name = str(data.get("name", "")).strip()

    try:
        weight = float(data.get("fullWeight", 0))
    except (ValueError, TypeError):
        weight = 0

    if not name or len(name) > 100:
        raise ValueError("Enter a valid food name.")

    if not math.isfinite(weight) or weight <= 0:
        raise ValueError("Initial weight must be positive.")

    return name, weight


# Get all registered foods
@app.get("/api/foods")
def get_foods():

    if session.get("role") not in ("chef", "manager"):
        return jsonify({"error": "Unauthorized"}), 403

    with lock:
        foods = read_food_catalog()

    return jsonify(foods)


# Add a new food
@app.post("/api/foods")
def create_food():

    if session.get("role") != "chef":
        return jsonify({"error": "Unauthorized"}), 403

    data = request.get_json(silent=True) or {}

    try:
        name, weight = validate_food(data)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    with lock:
        foods = read_food_catalog()

        if any(
            food["name"].casefold() == name.casefold()
            for food in foods
        ):
            return jsonify({
                "error": "Food already registered."
            }), 409

        food = {
            "id": str(uuid4()),
            "name": name,
            "fullWeight": weight
        }

        foods.append(food)
        write_food_catalog(foods)

    return jsonify({"ok": True, "food": food}), 201


# Edit registered food
@app.put("/api/foods/<food_id>")
def update_food(food_id):

    if session.get("role") != "chef":
        return jsonify({"error": "Unauthorized"}), 403

    data = request.get_json(silent=True) or {}

    try:
        name, weight = validate_food(data)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    with lock:
        foods = read_food_catalog()

        target = next(
            (f for f in foods if f["id"] == food_id),
            None
        )

        if target is None:
            return jsonify({"error": "Food not found"}), 404

        if any(
            f["id"] != food_id and
            f["name"].casefold() == name.casefold()
            for f in foods
        ):
            return jsonify({
                "error": "Food name already exists."
            }), 409

        target["name"] = name
        target["fullWeight"] = weight

        write_food_catalog(foods)

    return jsonify({"ok": True, "food": target})


# Delete registered food
@app.delete("/api/foods/<food_id>")
def remove_food(food_id):

    if session.get("role") != "chef":
        return jsonify({"error": "Unauthorized"}), 403

    with lock:
        foods = read_food_catalog()

        remaining = [
            f for f in foods if f["id"] != food_id
        ]

        if len(remaining) == len(foods):
            return jsonify({"error": "Food not found"}), 404

        write_food_catalog(remaining)

    return jsonify({"ok": True})


# ==========================================
# Manual Refill History (Excel)
# ==========================================

REFILL_FILE = Path(__file__).with_name("refill_history.xlsx")


def read_refill_history():
    if not REFILL_FILE.exists():
        return []

    wb = load_workbook(REFILL_FILE, data_only=True)

    try:
        ws = wb.active
        records = []

        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row[0]:
                continue

            records.append({
                "id": str(row[0]),
                "timestamp": str(row[1]),
                "sensor_id": str(row[2]),
                "food": str(row[3]),
                "amount_g": float(row[4] or 0)
            })

        return records

    finally:
        wb.close()


def save_refill_record(record):
    if REFILL_FILE.exists():
        wb = load_workbook(REFILL_FILE)
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "RefillHistory"
        ws.append([
            "id",
            "timestamp",
            "sensor_id",
            "food",
            "amount_g"
        ])

    try:
        ws = wb.active
        ws.append([
            record["id"],
            record["timestamp"],
            record["sensor_id"],
            record["food"],
            record["amount_g"]
        ])
        wb.save(REFILL_FILE)

    finally:
        wb.close()


@app.post("/api/refills")
def confirm_refill():
    if session.get("role") != "chef":
        return jsonify({"error": "Unauthorized"}), 403

    data = request.get_json(silent=True) or {}
    sensor_id = str(data.get("sensor_id", "")).strip()

    try:
        amount_g = float(data.get("amount_g"))
    except (TypeError, ValueError):
        return jsonify({
            "error": "Enter a valid refill amount."
        }), 400

    if not math.isfinite(amount_g) or amount_g <= 0:
        return jsonify({
            "error": "Refill amount must be positive."
        }), 400

    try:
        products = load_products()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    product = next(
        (p for p in products if p["sensor_id"] == sensor_id),
        None
    )

    if product is None or not product["name"]:
        return jsonify({
            "error": "Assigned food not found."
        }), 404

    record = {
        "id": str(uuid4()),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "sensor_id": sensor_id,
        "food": product["name"],
        "amount_g": amount_g
    }

    try:
        with lock:
            save_refill_record(record)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({
        "ok": True,
        "record": record
    }), 201


@app.get("/api/refills")
def get_refill_history():
    if session.get("role") not in ("chef", "manager"):
        return jsonify({"error": "Unauthorized"}), 403

    try:
        with lock:
            records = read_refill_history()

        records.sort(
            key=lambda item: item["timestamp"],
            reverse=True
        )

        return jsonify(records)

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ==========================================
# Run Flask Server
# ==========================================

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
