#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Подписание — Веб-приложение для коллективной подписи УКЭП.

Точка входа: создание приложения Flask, регистрация блюпринтов,
обработчики ошибок, CSRF-защита.
"""

import os

from flask import Flask, render_template
from flask_wtf.csrf import CSRFProtect, generate_csrf

from config import SECRET_KEY, MAX_CONTENT_LENGTH, APP_TITLE, ORG_SHORT_NAME
from database import get_db, close_db, init_db
from utils import get_current_user


def create_app():
    app = Flask(__name__)
    app.secret_key = SECRET_KEY
    app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH

    # CSRF
    csrf = CSRFProtect(app)

    # Исключаем API-эндпоинты подписания из CSRF (вызываются из JS)
    @csrf.exempt
    def exempt_api():
        pass

    @app.context_processor
    def inject_globals():
        return {
            "csrf_token": generate_csrf,
            "current_user": get_current_user(),
            "app_title": APP_TITLE,
            "org_short_name": ORG_SHORT_NAME,
        }

    app.teardown_appcontext(close_db)

    # --- Блюпринты ---
    from blueprints import auth, admin, sessions, api

    app.register_blueprint(auth.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(sessions.bp)

    # API-блюпринт: отключаем CSRF для эндпоинтов подписания
    app.register_blueprint(api.bp)
    csrf.exempt(api.bp)

    # --- Обработчики ошибок ---
    @app.errorhandler(404)
    def not_found(e):
        return render_template("error.html", code=404, message="Страница не найдена"), 404

    @app.errorhandler(403)
    def forbidden(e):
        return render_template("error.html", code=403, message="Доступ запрещён"), 403

    @app.errorhandler(413)
    def too_large(e):
        return render_template("error.html", code=413, message="Файл слишком большой (макс. 50 МБ)"), 413

    return app


# =========================================================================
# Точка входа
# =========================================================================

app = create_app()

if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host="127.0.0.1", port=port, debug=debug)
