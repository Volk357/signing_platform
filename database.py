"""
Абстракция базы данных: единый интерфейс для SQLite и PostgreSQL.
"""

import sqlite3
from datetime import datetime

from flask import g
from werkzeug.security import generate_password_hash

from config import (
    DB_PATH, DATABASE_URL, USE_POSTGRES,
    DEFAULT_ADMIN_LOGIN, DEFAULT_ADMIN_PASSWORD,
)

if USE_POSTGRES:
    import psycopg2
    import psycopg2.extras


# =========================================================================
# Обёртки для совместимости SQLite ↔ PostgreSQL
# =========================================================================

class DictRowWrapper(dict):
    """Обёртка словаря, совместимая с sqlite3.Row (доступ по ключу и индексу)."""

    def __init__(self, data, keys=None):
        super().__init__(data)
        self._keys = keys or list(data.keys())

    def __getitem__(self, key):
        if isinstance(key, int):
            return super().__getitem__(self._keys[key])
        return super().__getitem__(key)

    def keys(self):
        return self._keys


class PgCursorWrapper:
    """Обёртка курсора PostgreSQL для совместимости с sqlite3.Cursor."""

    def __init__(self, cursor):
        self._cursor = cursor

    def fetchone(self):
        row = self._cursor.fetchone()
        if row is None:
            return None
        if isinstance(row, dict):
            return DictRowWrapper(row)
        return DictRowWrapper(
            dict(row),
            keys=list(row.keys()) if hasattr(row, "keys") else None,
        )

    def fetchall(self):
        rows = self._cursor.fetchall()
        result = []
        for row in rows:
            if isinstance(row, dict):
                result.append(DictRowWrapper(row))
            else:
                result.append(DictRowWrapper(
                    dict(row),
                    keys=list(row.keys()) if hasattr(row, "keys") else None,
                ))
        return result

    def __iter__(self):
        return iter(self.fetchall())


class DBConnection:
    """Обёртка соединения с БД с единым интерфейсом."""

    def __init__(self, conn):
        self._conn = conn

    @staticmethod
    def _translate(sql):
        if USE_POSTGRES:
            return sql.replace("?", "%s")
        return sql

    def execute(self, sql, params=None):
        sql = self._translate(sql)
        if USE_POSTGRES:
            cur = self._conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
            cur.execute(sql, params or ())
            return PgCursorWrapper(cur)
        else:
            return self._conn.execute(sql, params) if params else self._conn.execute(sql)

    def executescript(self, script):
        if USE_POSTGRES:
            cur = self._conn.cursor()
            cur.execute(script)
            self._conn.commit()
        else:
            self._conn.executescript(script)

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


# =========================================================================
# Подключение
# =========================================================================

def _pg_connect():
    return psycopg2.connect(DATABASE_URL)


def _sqlite_connect():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_db():
    if "db" not in g:
        if USE_POSTGRES:
            g.db = DBConnection(_pg_connect())
        else:
            g.db = DBConnection(_sqlite_connect())
    return g.db


def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# =========================================================================
# Инициализация схемы
# =========================================================================

_SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'secretary',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    creator_id INTEGER,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL DEFAULT '',
    experts_count INTEGER NOT NULL DEFAULT 4,
    is_active INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (creator_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    file_hash TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    uploaded_at TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS signatures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL,
    signer_cn TEXT NOT NULL DEFAULT '',
    signer_org TEXT NOT NULL DEFAULT '',
    signer_thumbprint TEXT NOT NULL DEFAULT '',
    signer_serial TEXT NOT NULL DEFAULT '',
    signer_valid_to TEXT NOT NULL DEFAULT '',
    sig_stored_name TEXT NOT NULL,
    signed_at TEXT NOT NULL,
    is_secretary INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_users_login ON users(login);
CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token);
CREATE INDEX IF NOT EXISTS idx_sessions_creator ON sessions(creator_id);
CREATE INDEX IF NOT EXISTS idx_files_session ON files(session_id);
CREATE INDEX IF NOT EXISTS idx_sigs_file ON signatures(file_id);
"""

_SCHEMA_POSTGRES = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    login TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'secretary',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id SERIAL PRIMARY KEY,
    token TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    creator_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL DEFAULT '',
    experts_count INTEGER NOT NULL DEFAULT 4,
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS files (
    id SERIAL PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    file_hash TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS signatures (
    id SERIAL PRIMARY KEY,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    signer_cn TEXT NOT NULL DEFAULT '',
    signer_org TEXT NOT NULL DEFAULT '',
    signer_thumbprint TEXT NOT NULL DEFAULT '',
    signer_serial TEXT NOT NULL DEFAULT '',
    signer_valid_to TEXT NOT NULL DEFAULT '',
    sig_stored_name TEXT NOT NULL,
    signed_at TEXT NOT NULL,
    is_secretary INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_users_login ON users(login);
CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token);
CREATE INDEX IF NOT EXISTS idx_sessions_creator ON sessions(creator_id);
CREATE INDEX IF NOT EXISTS idx_files_session ON files(session_id);
CREATE INDEX IF NOT EXISTS idx_sigs_file ON signatures(file_id);
"""


def init_db():
    """Инициализация структуры БД + администратор по умолчанию."""
    if USE_POSTGRES:
        _init_postgres()
    else:
        _init_sqlite()


def _init_postgres():
    conn = _pg_connect()
    cur = conn.cursor()
    cur.execute(_SCHEMA_POSTGRES)
    conn.commit()

    # Миграция: expires_at
    try:
        cur.execute("ALTER TABLE sessions ADD COLUMN expires_at TEXT NOT NULL DEFAULT ''")
        conn.commit()
    except Exception:
        conn.rollback()

    # Администратор
    cur.execute("SELECT COUNT(*) FROM users")
    if cur.fetchone()[0] == 0:
        now = datetime.now().strftime("%d.%m.%Y %H:%M")
        cur.execute(
            "INSERT INTO users (login, password_hash, full_name, role, is_active, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (DEFAULT_ADMIN_LOGIN, generate_password_hash(DEFAULT_ADMIN_PASSWORD),
             "Администратор", "admin", 1, now),
        )
        print("  Создан администратор: логин=%s" % DEFAULT_ADMIN_LOGIN)
    conn.commit()
    conn.close()

    db_display = DATABASE_URL.split("@")[-1] if "@" in DATABASE_URL else "<postgres>"
    print("  [PostgreSQL] БД инициализирована: %s" % db_display)


def _init_sqlite():
    db = sqlite3.connect(str(DB_PATH))
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(_SCHEMA_SQLITE)

    # Миграция: expires_at
    cols = [row[1] for row in db.execute("PRAGMA table_info(sessions)").fetchall()]
    if "expires_at" not in cols:
        db.execute("ALTER TABLE sessions ADD COLUMN expires_at TEXT NOT NULL DEFAULT ''")
        db.commit()

    existing = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if existing == 0:
        now = datetime.now().strftime("%d.%m.%Y %H:%M")
        db.execute(
            "INSERT INTO users (login, password_hash, full_name, role, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (DEFAULT_ADMIN_LOGIN, generate_password_hash(DEFAULT_ADMIN_PASSWORD),
             "Администратор", "admin", 1, now),
        )
        print("  Создан администратор: логин=%s" % DEFAULT_ADMIN_LOGIN)

    db.commit()
    db.close()
    print("  [SQLite] БД инициализирована: %s" % DB_PATH)
