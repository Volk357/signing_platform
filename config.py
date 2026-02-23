"""
Конфигурация приложения.

Все чувствительные параметры читаются из переменных окружения.
Для локальной разработки создайте файл .env (см. .env.example).
"""

import os
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).parent.resolve()
UPLOAD_DIR = BASE_DIR / "uploads"
DB_PATH = BASE_DIR / "database.db"

UPLOAD_DIR.mkdir(exist_ok=True)

# ---------- Flask ----------
SECRET_KEY = os.environ.get("SECRET_KEY", uuid.uuid4().hex)
MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50 МБ

# ---------- Загружаемые файлы ----------
ALLOWED_EXTENSIONS = {"pdf", "xml"}

# ---------- Администратор по умолчанию ----------
DEFAULT_ADMIN_LOGIN = os.environ.get("ADMIN_LOGIN", "admin")
DEFAULT_ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "changeme")

# ---------- Срок жизни ссылки (дни) ----------
LINK_EXPIRY_DAYS = int(os.environ.get("LINK_EXPIRY_DAYS", "14"))

# ---------- База данных ----------
DATABASE_URL = os.environ.get("DATABASE_URL", "")
USE_POSTGRES = DATABASE_URL.startswith("postgresql://") or DATABASE_URL.startswith("postgres://")

# ---------- Брендинг (измените под свою организацию) ----------
ORG_SHORT_NAME = os.environ.get("ORG_SHORT_NAME", "")
ORG_FULL_NAME = os.environ.get("ORG_FULL_NAME", "")
APP_TITLE = os.environ.get("APP_TITLE", "Подписание")
