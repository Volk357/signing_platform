"""
Аутентификация: вход, выход, профиль, декораторы доступа.
"""

from functools import wraps

from flask import (
    Blueprint, render_template, request, redirect,
    url_for, flash, g, session as flask_session,
)
from werkzeug.security import check_password_hash, generate_password_hash

from database import get_db
from utils import get_current_user

bp = Blueprint("auth", __name__)


# =========================================================================
# Декораторы
# =========================================================================

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user:
            return redirect(url_for("auth.login"))
        g.user = user
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user:
            return redirect(url_for("auth.login"))
        if user["role"] != "admin":
            flash("Доступ только для администратора", "error")
            return redirect(url_for("sessions.dashboard"))
        g.user = user
        return f(*args, **kwargs)
    return decorated


# =========================================================================
# Маршруты
# =========================================================================

@bp.route("/login", methods=["GET", "POST"])
def login():
    if get_current_user():
        return redirect(url_for("sessions.dashboard"))

    if request.method == "POST":
        login_str = request.form.get("login", "").strip()
        password = request.form.get("password", "")

        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE login = ?", (login_str,)
        ).fetchone()

        if user and user["is_active"] and check_password_hash(user["password_hash"], password):
            flask_session.permanent = True
            flask_session["user_id"] = user["id"]
            return redirect(url_for("sessions.dashboard"))

        if user and not user["is_active"]:
            flash("Учётная запись отключена. Обратитесь к администратору.", "error")
        else:
            flash("Неверный логин или пароль", "error")

    return render_template("login.html")


@bp.route("/logout")
def logout():
    flask_session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        old_pwd = request.form.get("old_password", "")
        new_pwd = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")

        if not check_password_hash(g.user["password_hash"], old_pwd):
            flash("Неверный текущий пароль", "error")
        elif len(new_pwd) < 6:
            flash("Новый пароль — минимум 6 символов", "error")
        elif new_pwd != confirm:
            flash("Пароли не совпадают", "error")
        else:
            db = get_db()
            db.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (generate_password_hash(new_pwd), g.user["id"]),
            )
            db.commit()
            flash("Пароль изменён", "success")
            return redirect(url_for("sessions.dashboard"))

    return render_template("profile.html")
