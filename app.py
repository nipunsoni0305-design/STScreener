from flask import Flask, render_template, request, redirect, session, jsonify
import os, threading
from datetime import datetime

from fundamental_screen import (
    run_pipeline,
    run_diagnostic_logic,
    get_final_buy_data
)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "secret123")
APP_PIN = os.environ.get("APP_PIN", "1234")

task = {"running": False, "msg": "", "done": False}


# ---------- AUTH ----------
def login_required(f):
    from functools import wraps
    @wraps(f)
    def wrap(*args, **kwargs):
        if not session.get("login"):
            return redirect("/")
        return f(*args, **kwargs)
    return wrap


@app.route("/", methods=["GET","POST"])
def login():
    if request.method == "POST":
        if request.form.get("pin") == APP_PIN:
            session["login"] = True
            return redirect("/dashboard")
    return render_template("login.html")


@app.route("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html",
                           now=datetime.now().strftime("%d %b %Y %H:%M"))


# ---------- RUN ----------
@app.route("/run", methods=["POST"])
@login_required
def run():
    if task["running"]:
        return jsonify({"status":"running"})

    def job():
        task["running"] = True
        task["done"] = False
        try:
            task["msg"] = "Running scan..."
            run_pipeline(task)
            task["msg"] = "Completed!"
            task["done"] = True
        except Exception as e:
            task["msg"] = str(e)
        task["running"] = False

    threading.Thread(target=job).start()
    return jsonify({"status":"started"})


@app.route("/status")
@login_required
def status():
    return jsonify(task)


# ---------- FINAL ----------
@app.route("/final")
@login_required
def final():
    query = request.args.get("q","").lower()
    min_score = int(request.args.get("min_score", 0))
    strong_only = request.args.get("strong") == "1"

    headers, rows = get_final_buy_data()

    filtered = []
    for r in rows:
        score = int(r[9]) if r[9] else 0

        if query and query not in " ".join(r).lower():
            continue
        if score < min_score:
            continue
        if strong_only and score < 6:
            continue

        filtered.append(r)

    return render_template("finalbuy.html", headers=headers, rows=filtered)

# ---------- DIAGNOSTIC ----------
@app.route("/diagnostic", methods=["GET","POST"])
@login_required
def diagnostic():
    result=None
    if request.method=="POST":
        symbol=request.form.get("symbol").upper()
        result=run_diagnostic_logic(symbol)
    return render_template("diagnostic.html", result=result)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)