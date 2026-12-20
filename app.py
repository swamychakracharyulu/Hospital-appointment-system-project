import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SLOTS = ["09:00", "09:30", "10:00", "10:30", "11:00", "11:30", "12:00", "12:30",
         "14:00", "14:30", "15:00", "15:30", "16:00", "16:30"]


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        DATABASE=os.environ.get("DATABASE_PATH", os.path.join(BASE_DIR, "hospital.db")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)

    # ---------- database ----------
    def get_db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DATABASE"])
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        return g.db

    @app.teardown_appcontext
    def close_db(_):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def init_db():
        db = get_db()
        with open(os.path.join(BASE_DIR, "schema.sql")) as f:
            db.executescript(f.read())
        if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            seed(db)
        db.commit()

    def seed(db):
        admin_pw = os.environ.get("ADMIN_PASSWORD", "admin123")
        db.execute("INSERT INTO users(name,email,password_hash,role) VALUES (?,?,?,'admin')",
                   ("Administrator", "admin@hospital.local", generate_password_hash(admin_pw)))
        for d in ["General Medicine", "Cardiology", "Orthopedics", "Pediatrics", "Dermatology"]:
            db.execute("INSERT INTO departments(name) VALUES (?)", (d,))
        docs = [("Dr. Ravi Kumar", "ravi@hospital.local", 1, "General Physician", 300),
                ("Dr. Anitha Rao", "anitha@hospital.local", 2, "Cardiologist", 600),
                ("Dr. Suresh Babu", "suresh@hospital.local", 3, "Orthopedic Surgeon", 500),
                ("Dr. Meena Iyer", "meena@hospital.local", 4, "Pediatrician", 400)]
        for name, email, dept, spec, fee in docs:
            cur = db.execute("INSERT INTO users(name,email,password_hash,role) VALUES (?,?,?,'doctor')",
                             (name, email, generate_password_hash("doctor123")))
            db.execute("INSERT INTO doctors(user_id,department_id,specialization,fee) VALUES (?,?,?,?)",
                       (cur.lastrowid, dept, spec, fee))

    app.init_db = init_db
    with app.app_context():
        init_db()

    # ---------- auth helpers ----------
    @app.before_request
    def load_user_and_csrf():
        uid = session.get("user_id")
        g.user = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() if uid else None
        if request.method == "POST" and not app.config.get("TESTING_NO_CSRF"):
            if not secrets.compare_digest(request.form.get("csrf_token", ""), session.get("csrf", "x")):
                abort(400, "Invalid CSRF token")

    @app.context_processor
    def inject():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        return {"csrf_token": session["csrf"], "current_user": g.get("user")}

    def login_required(*roles):
        def deco(fn):
            @wraps(fn)
            def wrapper(*a, **kw):
                if g.user is None:
                    return redirect(url_for("login", next=request.path))
                if roles and g.user["role"] not in roles:
                    abort(403)
                return fn(*a, **kw)
            return wrapper
        return deco

    # ---------- public pages ----------
    @app.route("/")
    def index():
        db = get_db()
        doctors = db.execute("""SELECT d.id, u.name, d.specialization, d.fee, dp.name AS dept
                                FROM doctors d JOIN users u ON u.id=d.user_id
                                JOIN departments dp ON dp.id=d.department_id ORDER BY u.name""").fetchall()
        return render_template("index.html", doctors=doctors)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            pw = request.form.get("password", "")
            if not name or "@" not in email or len(pw) < 6:
                flash("Enter a name, valid email and a password of at least 6 characters.", "error")
            else:
                try:
                    get_db().execute(
                        "INSERT INTO users(name,email,phone,password_hash,role) VALUES (?,?,?,?,'patient')",
                        (name, email, phone, generate_password_hash(pw)))
                    get_db().commit()
                    flash("Account created. Please log in.", "ok")
                    return redirect(url_for("login"))
                except sqlite3.IntegrityError:
                    flash("That email is already registered.", "error")
        return render_template("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            u = get_db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
                session.clear()
                session["user_id"] = u["id"]
                session["csrf"] = secrets.token_hex(16)
                nxt = request.args.get("next", "")
                if nxt.startswith("/") and not nxt.startswith("//"):
                    return redirect(nxt)
                return redirect(url_for("home_for_role"))
            flash("Invalid email or password.", "error")
        return render_template("login.html")

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        return redirect(url_for("index"))

    @app.route("/home")
    @login_required()
    def home_for_role():
        return redirect(url_for({"patient": "my_appointments", "doctor": "doctor_dashboard",
                                 "admin": "admin"}[g.user["role"]]))

    # ---------- patient ----------
    def free_slots(doctor_id, day):
        taken = {r["slot"] for r in get_db().execute(
            "SELECT slot FROM appointments WHERE doctor_id=? AND date=? AND status<>'cancelled'",
            (doctor_id, day))}
        slots = [s for s in SLOTS if s not in taken]
        if day == date.today().isoformat():
            now = datetime.now().strftime("%H:%M")
            slots = [s for s in slots if s > now]
        return slots

    @app.route("/book", methods=["GET", "POST"])
    @login_required("patient")
    def book():
        db = get_db()
        doctors = db.execute("""SELECT d.id, u.name, d.specialization, dp.name AS dept
                                FROM doctors d JOIN users u ON u.id=d.user_id
                                JOIN departments dp ON dp.id=d.department_id ORDER BY u.name""").fetchall()
        today = date.today()
        max_day = today + timedelta(days=60)
        sel_doc = request.values.get("doctor_id", type=int)
        sel_date = request.values.get("date", "")
        slots = []
        if sel_doc and sel_date:
            try:
                d = date.fromisoformat(sel_date)
                if today <= d <= max_day and d.weekday() != 6:
                    slots = free_slots(sel_doc, sel_date)
                else:
                    flash("Pick a date within the next 60 days (no Sundays).", "error")
            except ValueError:
                flash("Invalid date.", "error")
        if request.method == "POST" and request.form.get("slot"):
            slot = request.form["slot"]
            if slot in slots:
                try:
                    db.execute("""INSERT INTO appointments(patient_id,doctor_id,date,slot,reason)
                                  VALUES (?,?,?,?,?)""",
                               (g.user["id"], sel_doc, sel_date, slot, request.form.get("reason", "")[:300]))
                    db.commit()
                    flash("Appointment booked.", "ok")
                    return redirect(url_for("my_appointments"))
                except sqlite3.IntegrityError:
                    flash("Sorry, that slot was just taken. Choose another.", "error")
                    slots = free_slots(sel_doc, sel_date)
            else:
                flash("That slot is not available.", "error")
        return render_template("book.html", doctors=doctors, slots=slots, sel_doc=sel_doc,
                               sel_date=sel_date, min_date=today.isoformat(), max_date=max_day.isoformat())

    @app.route("/my-appointments")
    @login_required("patient")
    def my_appointments():
        rows = get_db().execute("""SELECT a.*, u.name AS doctor, d.specialization
                                   FROM appointments a JOIN doctors d ON d.id=a.doctor_id
                                   JOIN users u ON u.id=d.user_id
                                   WHERE a.patient_id=? ORDER BY a.date DESC, a.slot DESC""",
                                (g.user["id"],)).fetchall()
        return render_template("my_appointments.html", rows=rows, today=date.today().isoformat())

    @app.route("/appointments/<int:aid>/cancel", methods=["POST"])
    @login_required("patient", "admin")
    def cancel(aid):
        db = get_db()
        a = db.execute("SELECT * FROM appointments WHERE id=?", (aid,)).fetchone()
        if not a or (g.user["role"] == "patient" and a["patient_id"] != g.user["id"]):
            abort(404)
        if a["status"] == "booked":
            db.execute("UPDATE appointments SET status='cancelled' WHERE id=?", (aid,))
            db.commit()
            flash("Appointment cancelled.", "ok")
        return redirect(request.referrer or url_for("home_for_role"))

    # ---------- doctor ----------
    @app.route("/doctor")
    @login_required("doctor")
    def doctor_dashboard():
        db = get_db()
        doc = db.execute("SELECT id FROM doctors WHERE user_id=?", (g.user["id"],)).fetchone()
        day = request.args.get("date", date.today().isoformat())
        rows = db.execute("""SELECT a.*, u.name AS patient, u.phone FROM appointments a
                             JOIN users u ON u.id=a.patient_id
                             WHERE a.doctor_id=? AND a.date=? AND a.status<>'cancelled'
                             ORDER BY a.slot""", (doc["id"], day)).fetchall()
        return render_template("doctor.html", rows=rows, day=day)

    @app.route("/doctor/appointments/<int:aid>/complete", methods=["POST"])
    @login_required("doctor")
    def complete(aid):
        db = get_db()
        r = db.execute("""UPDATE appointments SET status='completed' WHERE id=? AND status='booked'
                          AND doctor_id=(SELECT id FROM doctors WHERE user_id=?)""",
                       (aid, g.user["id"]))
        db.commit()
        if r.rowcount == 0:
            abort(404)
        flash("Marked as completed.", "ok")
        return redirect(request.referrer or url_for("doctor_dashboard"))

    # ---------- admin ----------
    @app.route("/admin")
    @login_required("admin")
    def admin():
        db = get_db()
        stats = {
            "patients": db.execute("SELECT COUNT(*) FROM users WHERE role='patient'").fetchone()[0],
            "doctors": db.execute("SELECT COUNT(*) FROM doctors").fetchone()[0],
            "booked": db.execute("SELECT COUNT(*) FROM appointments WHERE status='booked'").fetchone()[0],
            "completed": db.execute("SELECT COUNT(*) FROM appointments WHERE status='completed'").fetchone()[0],
        }
        appts = db.execute("""SELECT a.*, p.name AS patient, du.name AS doctor
                              FROM appointments a JOIN users p ON p.id=a.patient_id
                              JOIN doctors d ON d.id=a.doctor_id JOIN users du ON du.id=d.user_id
                              ORDER BY a.date DESC, a.slot DESC LIMIT 50""").fetchall()
        depts = db.execute("SELECT * FROM departments ORDER BY name").fetchall()
        return render_template("admin.html", stats=stats, appts=appts, depts=depts)

    @app.route("/admin/department", methods=["POST"])
    @login_required("admin")
    def add_department():
        name = request.form.get("name", "").strip()
        if name:
            try:
                get_db().execute("INSERT INTO departments(name) VALUES (?)", (name,))
                get_db().commit()
                flash("Department added.", "ok")
            except sqlite3.IntegrityError:
                flash("Department already exists.", "error")
        return redirect(url_for("admin"))

    @app.route("/admin/doctor", methods=["POST"])
    @login_required("admin")
    def add_doctor():
        f = request.form
        try:
            db = get_db()
            cur = db.execute("INSERT INTO users(name,email,password_hash,role) VALUES (?,?,?,'doctor')",
                             (f["name"].strip(), f["email"].strip().lower(),
                              generate_password_hash(f["password"])))
            db.execute("INSERT INTO doctors(user_id,department_id,specialization,fee) VALUES (?,?,?,?)",
                       (cur.lastrowid, int(f["department_id"]), f.get("specialization", ""),
                        int(f.get("fee") or 300)))
            db.commit()
            flash("Doctor added.", "ok")
        except (sqlite3.IntegrityError, KeyError, ValueError):
            get_db().rollback()
            flash("Could not add doctor (check fields / duplicate email).", "error")
        return redirect(url_for("admin"))

    @app.route("/healthz")
    def healthz():
        get_db().execute("SELECT 1")
        return "ok"

    return app


app = create_app() if os.environ.get("FLASK_RUN_FROM_CLI") != "1" else None
