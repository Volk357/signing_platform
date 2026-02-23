"""
Вспомогательные функции.
"""

import hashlib
from datetime import datetime

from flask import session as flask_session, g

from config import ALLOWED_EXTENSIONS, LINK_EXPIRY_DAYS
from database import get_db


# =========================================================================
# Файловые утилиты
# =========================================================================

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def compute_hash(filepath):
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def format_size(size):
    if size < 1024:
        return "%d Б" % size
    elif size < 1048576:
        return "%.1f КБ" % (size / 1024.0)
    else:
        return "%.1f МБ" % (size / 1048576.0)


# =========================================================================
# Пользователи и сессии
# =========================================================================

def get_current_user():
    user_id = flask_session.get("user_id")
    if not user_id:
        return None
    db = get_db()
    return db.execute(
        "SELECT * FROM users WHERE id = ? AND is_active = 1", (user_id,)
    ).fetchone()


def get_session_by_token(token):
    db = get_db()
    return db.execute("SELECT * FROM sessions WHERE token = ?", (token,)).fetchone()


def get_session_files(session_id):
    db = get_db()
    return db.execute(
        "SELECT * FROM files WHERE session_id = ? ORDER BY original_name",
        (session_id,),
    ).fetchall()


def get_file_signatures(file_id):
    db = get_db()
    return db.execute(
        "SELECT * FROM signatures WHERE file_id = ? ORDER BY signed_at",
        (file_id,),
    ).fetchall()


def get_session_status(session_id):
    files = get_session_files(session_id)
    all_signers = {}
    files_info = []

    for f in files:
        sigs = get_file_signatures(f["id"])
        signers = []
        for s in sigs:
            cn = s["signer_cn"] or "Неизвестный"
            signers.append({
                "cn": cn,
                "org": s["signer_org"],
                "thumbprint": s["signer_thumbprint"],
                "signed_at": s["signed_at"],
                "is_secretary": s["is_secretary"],
            })
            key = s["signer_thumbprint"] or cn
            if key not in all_signers:
                all_signers[key] = {
                    "cn": cn,
                    "org": s["signer_org"],
                    "is_secretary": s["is_secretary"],
                    "files_signed": 0,
                }
            all_signers[key]["files_signed"] += 1

        files_info.append({
            "id": f["id"],
            "name": f["original_name"],
            "size": format_size(f["file_size"]),
            "hash": f["file_hash"][:16] + "...",
            "signers": signers,
            "sig_count": len(sigs),
        })

    return {
        "files": files_info,
        "signers": list(all_signers.values()),
        "total_files": len(files),
    }


def can_access_session(user, sess):
    if user["role"] == "admin":
        return True
    return sess["creator_id"] == user["id"]


def is_session_expired(sess):
    """Проверяем, истёк ли срок жизни ссылки."""
    expires_at = sess["expires_at"] if sess["expires_at"] else ""
    if not expires_at:
        return False
    try:
        exp_dt = datetime.strptime(expires_at, "%d.%m.%Y %H:%M")
        return datetime.now() > exp_dt
    except ValueError:
        return False


def format_expires(sess):
    """Человекочитаемый формат даты истечения."""
    expires_at = sess["expires_at"] if sess["expires_at"] else ""
    if not expires_at:
        return "Бессрочно"
    try:
        exp_dt = datetime.strptime(expires_at, "%d.%m.%Y %H:%M")
        now = datetime.now()
        if now > exp_dt:
            return "Истекла %s" % expires_at
        delta = exp_dt - now
        if delta.days > 1:
            return "%s (через %d дн.)" % (expires_at, delta.days)
        elif delta.days == 1:
            return "%s (завтра)" % expires_at
        else:
            hours = delta.seconds // 3600
            return "%s (через %d ч.)" % (expires_at, hours)
    except ValueError:
        return expires_at


def escape_html(text):
    """Экранирование HTML."""
    if not text:
        return "—"
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )
