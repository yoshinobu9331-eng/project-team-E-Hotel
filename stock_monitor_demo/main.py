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
# Run Flask Server
# ==========================================

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
