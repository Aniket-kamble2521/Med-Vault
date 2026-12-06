from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import login_user, logout_user

from app_pkg.db import get_db
from app_pkg.extensions import login_manager
from app_pkg.models import User
from app_pkg.services.security import hash_password, verify_password

auth_bp = Blueprint("auth", __name__)


@login_manager.user_loader
def load_user(user_id: str):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    db = get_db()
    row = db.execute("SELECT id, username, portal_role FROM users WHERE id = ?", (uid,)).fetchone()
    if not row:
        return None
    return User(row["id"], row["username"], row["portal_role"])


def _login_role() -> str | None:
    raw = (request.values.get("role") or "").strip().lower()
    if raw in ("doctor", "patient"):
        return raw
    return None


def _is_safe_next(target: str) -> bool:
    return bool(target) and target.startswith("/") and not target.startswith("//")


def _find_user_for_role(db, username: str, role: str):
    row = db.execute(
        "SELECT id, username, password_hash, portal_role, onboarding_done FROM users WHERE username = ? AND portal_role = ?",
        (username, role),
    ).fetchone()
    if row:
        return [row]
    return db.execute(
        "SELECT id, username, password_hash, portal_role, onboarding_done FROM users WHERE LOWER(username) = LOWER(?) AND portal_role = ?",
        (username, role),
    ).fetchall()


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    role = _login_role()
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        effective_role = (_login_role() or "patient").lower()
        if effective_role not in ("doctor", "patient"):
            effective_role = "patient"
        if len(username) < 3 or len(password) < 6:
            flash("Username must be >= 3 chars and password >= 6 chars.")
            return render_template("register.html", role=effective_role)

        db = get_db()
        existing = db.execute(
            "SELECT id FROM users WHERE LOWER(username) = LOWER(?) AND portal_role = ?",
            (username, effective_role),
        ).fetchone()
        if existing:
            flash("That username is already taken for this role.")
            return render_template("register.html", role=effective_role)

        try:
            cur = db.execute(
                "INSERT INTO users (username, password_hash, portal_role) VALUES (?, ?, ?)",
                (username, hash_password(password), effective_role),
            )
            uid = cur.lastrowid
            if not uid:
                created = db.execute(
                    "SELECT id FROM users WHERE username = ? AND portal_role = ?",
                    (username, effective_role),
                ).fetchone()
                uid = created["id"] if created else None
            if effective_role == "patient" and uid:
                db.execute(
                    "UPDATE users SET theme_accent = ?, theme_mode = ? WHERE id = ?",
                    ("#334155", "light", int(uid)),
                )
            db.commit()
            if uid:
                login_user(User(int(uid), username, effective_role), remember=True)
                flash("Account created! Complete your profile setup to continue.")
                return redirect(url_for("core.onboarding"))
            flash("Account created. Please log in.")
            return redirect(url_for("auth.login", role=effective_role))
        except Exception as e:
            db.rollback()
            current_app.logger.error(f"Registration error: {e}", exc_info=True)
            flash("Could not create account. Please try a different username.")
            return render_template("register.html", role=effective_role)
    return render_template("register.html", role=role)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    explicit_role = _login_role()
    next_url = (request.values.get("next") or "").strip()

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        db = get_db()

        candidate_roles = [explicit_role] if explicit_role else (
            ["doctor", "patient"] if next_url.startswith("/doctor") else ["patient", "doctor"]
        )

        matched_row = None
        needs_migration = False
        for r in candidate_roles:
            rows = _find_user_for_role(db, username, r)
            for candidate in rows:
                ok, mig = verify_password(password, candidate["password_hash"])
                if ok:
                    matched_row = candidate
                    needs_migration = mig
                    break
            if matched_row:
                break

        if not matched_row:
            if explicit_role:
                other_role = "patient" if explicit_role == "doctor" else "doctor"
                other_rows = _find_user_for_role(db, username, other_role)
                if other_rows:
                    if other_role == "patient":
                        flash("This account is registered as a Patient. Please use the Patient Login page.")
                    else:
                        flash("This account is registered as a Doctor. Please use the Doctor Login page.")
                    return render_template("login.html", role=explicit_role, next_url=next_url)
            flash("Invalid username or password.")
            return render_template("login.html", role=explicit_role, next_url=next_url)

        if needs_migration:
            db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), matched_row["id"]))
            db.commit()

        db_role = (matched_row["portal_role"] or "patient").strip().lower()
        login_user(User(matched_row["id"], matched_row["username"], db_role), remember=True)

        if not matched_row["onboarding_done"]:
            return redirect(url_for("core.onboarding"))

        if _is_safe_next(next_url) and next_url.split("?", 1)[0].rstrip("/") != "/onboarding/complete":
            if db_role == "doctor" and next_url.startswith("/doctor"):
                return redirect(next_url)
            if db_role == "patient" and not next_url.startswith("/doctor"):
                return redirect(next_url)

        if db_role == "doctor":
            return redirect(url_for("core.doctor_dashboard"))
        return redirect(url_for("core.dashboard"))
    return render_template("login.html", role=explicit_role, next_url=next_url)


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    logout_user()
    return redirect(url_for("core.index"))

