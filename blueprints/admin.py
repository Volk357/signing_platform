"""
Администрирование: управление пользователями.
"""

from datetime import datetime

from flask import (
    Blueprint, render_template, request, redirect,
    url_for, flash, g, abort,
)
from werkzeug.security import generate_password_hash

from database import get_db
from blueprints.auth import admin_required

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.route("/users")
@admin_required
def users_list():
    db = get_db()
    users = db.execute("SELECT * FROM users ORDER BY role, full_name").fetchall()

    users_info = []
    for u in users:
        count = db.execute(
            "SELECT COUNT(*) FROM sessions WHERE creator_id = ?", (u["id"],)
        ).fetchone()[0]
        users_info.append({"user": u, "session_count": count})

    return render_template("admin_users.html", users=users_info)


@bp.route("/users/create", methods=["GET", "POST"])
@admin_required
def create_user():
    if request.method == "POST":
        login_str = request.form.get("login", "").strip().lower()
        password = request.form.get("password", "")
        full_name = request.form.get("full_name", "").strip()
        role = request.form.get("role", "secretary")

        if not login_str or not password:
            flash("Заполните логин и пароль", "error")
            return render_template("admin_user_form.html", mode="create")

        if len(password) < 6:
            flash("Пароль — минимум 6 символов", "error")
            return render_template("admin_user_form.html", mode="create")

        if role not in ("admin", "secretary"):
            role = "secretary"

        db = get_db()
        existing = db.execute(
            "SELECT id FROM users WHERE login = ?", (login_str,)
        ).fetchone()
        if existing:
            flash("Логин занят", "error")
            return render_template("admin_user_form.html", mode="create")

        now = datetime.now().strftime("%d.%m.%Y %H:%M")
        db.execute(
            "INSERT INTO users (login, password_hash, full_name, role, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (login_str, generate_password_hash(password), full_name, role, 1, now),
        )
        db.commit()
        flash("Пользователь «%s» создан" % (full_name or login_str), "success")
        return redirect(url_for("admin.users_list"))

    return render_template("admin_user_form.html", mode="create")


@bp.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_user(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        abort(404)

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        role = request.form.get("role", "secretary")
        new_password = request.form.get("new_password", "").strip()

        if role not in ("admin", "secretary"):
            role = "secretary"

        if user["id"] == g.user["id"] and role != "admin":
            flash("Нельзя снять роль администратора с самого себя", "error")
            return render_template("admin_user_form.html", mode="edit", edit_user=user)

        db.execute(
            "UPDATE users SET full_name = ?, role = ? WHERE id = ?",
            (full_name, role, user_id),
        )

        if new_password:
            if len(new_password) < 6:
                flash("Пароль — минимум 6 символов", "error")
                return render_template("admin_user_form.html", mode="edit", edit_user=user)
            db.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (generate_password_hash(new_password), user_id),
            )

        db.commit()
        flash("Пользователь обновлён", "success")
        return redirect(url_for("admin.users_list"))

    return render_template("admin_user_form.html", mode="edit", edit_user=user)


@bp.route("/users/<int:user_id>/toggle", methods=["POST"])
@admin_required
def toggle_user(user_id):
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        abort(404)

    if user["id"] == g.user["id"]:
        flash("Нельзя отключить свою учётную запись", "error")
        return redirect(url_for("admin.users_list"))

    new_state = 0 if user["is_active"] else 1
    db.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_state, user_id))
    db.commit()

    action = "включён" if new_state else "отключён"
    flash("Пользователь «%s» %s" % (user["full_name"], action), "success")
    return redirect(url_for("admin.users_list"))
