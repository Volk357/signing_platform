"""
Сессии подписания: панель управления, создание, просмотр, скачивание, удаление.
"""

import re
import uuid
import shutil
import zipfile
import tempfile
from datetime import datetime, timedelta

from flask import (
    Blueprint, render_template, request, redirect,
    url_for, flash, g, abort, send_file,
)
from werkzeug.utils import secure_filename

from config import UPLOAD_DIR, LINK_EXPIRY_DAYS, USE_POSTGRES
from database import get_db
from blueprints.auth import login_required
from utils import (
    allowed_file, compute_hash,
    get_session_by_token, get_session_files, get_file_signatures,
    get_session_status, can_access_session,
    is_session_expired, format_expires,
)

bp = Blueprint("sessions", __name__)


# =========================================================================
# Панель управления
# =========================================================================

@bp.route("/")
@login_required
def dashboard():
    db = get_db()
    user = g.user

    if user["role"] == "admin":
        sessions = db.execute(
            "SELECT s.*, u.full_name as creator_name "
            "FROM sessions s LEFT JOIN users u ON s.creator_id = u.id "
            "ORDER BY s.created_at DESC LIMIT 100"
        ).fetchall()
    else:
        sessions = db.execute(
            "SELECT s.*, u.full_name as creator_name "
            "FROM sessions s LEFT JOIN users u ON s.creator_id = u.id "
            "WHERE s.creator_id = ? "
            "ORDER BY s.created_at DESC LIMIT 100",
            (user["id"],),
        ).fetchall()

    sessions_info = []
    for s in sessions:
        status = get_session_status(s["id"])
        expired = is_session_expired(s)
        sessions_info.append({
            "id": s["id"],
            "token": s["token"],
            "title": s["title"],
            "creator_name": s["creator_name"] or "—",
            "created_at": s["created_at"],
            "expires_at": format_expires(s),
            "is_active": s["is_active"],
            "is_expired": expired,
            "total_files": status["total_files"],
            "total_signers": len(status["signers"]),
            "signers_count": s["experts_count"],
        })

    return render_template("dashboard.html", sessions=sessions_info)


# =========================================================================
# Создание сессии
# =========================================================================

@bp.route("/create", methods=["GET", "POST"])
@login_required
def create_session():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        experts_count = int(request.form.get("signers_count", 5))

        if not title:
            flash("Укажите название месторождения/участка", "error")
            return render_template("create.html", link_expiry_days=LINK_EXPIRY_DAYS)

        token = uuid.uuid4().hex[:16]
        now = datetime.now()
        now_str = now.strftime("%d.%m.%Y %H:%M")

        custom_days = request.form.get("expiry_days", "")
        if custom_days and custom_days.isdigit() and int(custom_days) > 0:
            expiry_days = int(custom_days)
        else:
            expiry_days = LINK_EXPIRY_DAYS
        expires_at = (now + timedelta(days=expiry_days)).strftime("%d.%m.%Y %H:%M")

        db = get_db()

        if USE_POSTGRES:
            cur = db.execute(
                "INSERT INTO sessions (token, title, creator_id, created_at, expires_at, experts_count) "
                "VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
                (token, title, g.user["id"], now_str, expires_at, experts_count),
            )
            session_id = cur.fetchone()[0]
        else:
            db.execute(
                "INSERT INTO sessions (token, title, creator_id, created_at, expires_at, experts_count) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (token, title, g.user["id"], now_str, expires_at, experts_count),
            )
            session_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]

        session_dir = UPLOAD_DIR / token
        session_dir.mkdir(exist_ok=True)

        uploaded = 0
        for f in request.files.getlist("files"):
            if f and f.filename and allowed_file(f.filename):
                orig_name = secure_filename(f.filename)
                if not orig_name:
                    orig_name = f.filename
                stored = "%s_%s" % (uuid.uuid4().hex[:8], orig_name)
                filepath = session_dir / stored
                f.save(str(filepath))

                file_hash = compute_hash(str(filepath))
                file_size = filepath.stat().st_size

                db.execute(
                    "INSERT INTO files (session_id, original_name, stored_name, "
                    "file_hash, file_size, uploaded_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (session_id, orig_name, stored, file_hash, file_size, now_str),
                )
                uploaded += 1

        db.commit()

        if uploaded == 0:
            flash("Не загружено ни одного файла (допустимы PDF, XML)", "error")
            return render_template("create.html", link_expiry_days=LINK_EXPIRY_DAYS)

        flash("Сессия создана! Файлов: %d. Ссылка действует до %s" % (uploaded, expires_at), "success")
        return redirect(url_for("sessions.session_detail", token=token))

    return render_template("create.html", link_expiry_days=LINK_EXPIRY_DAYS)


# =========================================================================
# Детали сессии
# =========================================================================

@bp.route("/session/<token>")
@login_required
def session_detail(token):
    sess = get_session_by_token(token)
    if not sess:
        abort(404)
    if not can_access_session(g.user, sess):
        flash("У вас нет доступа к этой сессии", "error")
        return redirect(url_for("sessions.dashboard"))

    status = get_session_status(sess["id"])
    sign_url = request.url_root.rstrip("/") + url_for("api.expert_sign", token=token)
    expired = is_session_expired(sess)

    return render_template(
        "session.html", session=sess, status=status,
        sign_url=sign_url, expired=expired,
        expires_display=format_expires(sess),
    )


@bp.route("/session/<token>/toggle", methods=["POST"])
@login_required
def session_toggle(token):
    sess = get_session_by_token(token)
    if not sess or not can_access_session(g.user, sess):
        abort(403)
    db = get_db()
    new_state = 0 if sess["is_active"] else 1
    db.execute("UPDATE sessions SET is_active = ? WHERE id = ?", (new_state, sess["id"]))
    db.commit()
    return redirect(url_for("sessions.session_detail", token=token))


@bp.route("/session/<token>/extend", methods=["POST"])
@login_required
def session_extend(token):
    """Продлить срок жизни ссылки."""
    sess = get_session_by_token(token)
    if not sess or not can_access_session(g.user, sess):
        abort(403)
    db = get_db()
    new_expires = (datetime.now() + timedelta(days=LINK_EXPIRY_DAYS)).strftime("%d.%m.%Y %H:%M")
    db.execute("UPDATE sessions SET expires_at = ? WHERE id = ?", (new_expires, sess["id"]))
    db.commit()
    flash("Ссылка продлена до %s" % new_expires, "success")
    return redirect(url_for("sessions.session_detail", token=token))


@bp.route("/session/<token>/download")
@login_required
def session_download(token):
    sess = get_session_by_token(token)
    if not sess or not can_access_session(g.user, sess):
        abort(403)

    session_dir = UPLOAD_DIR / token
    files = get_session_files(sess["id"])

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    tmp_path = tmp.name
    tmp.close()

    def _sanitize(name):
        return re.sub(r'[<>:"/\\|?*]', "_", name).strip()

    def _folder_label(ext):
        if ext == "pdf":
            return "в человекочитаемом виде"
        elif ext == "xml":
            return "в машиночитаемом виде"
        return ""

    title = _sanitize(sess["title"])
    base_prefix = "Заключение_государственной_экспертизы_%s" % title

    with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            orig = f["original_name"]
            ext_lower = orig.rsplit(".", 1)[1].lower() if "." in orig else ""

            label = _folder_label(ext_lower)
            folder = "%s %s" % (base_prefix, label) if label else base_prefix
            zip_filename = "%s.%s" % (base_prefix, ext_lower) if ext_lower else base_prefix

            src = session_dir / f["stored_name"]
            if src.exists():
                zf.write(str(src), "%s/%s" % (folder, zip_filename))

            sigs = get_file_signatures(f["id"])
            for s in sigs:
                sig_src = session_dir / s["sig_stored_name"]
                if not sig_src.exists():
                    continue
                cn = (s["signer_cn"] or "").strip()
                signer_label = _sanitize(cn) if cn else "unknown"
                if ext_lower:
                    sig_name = "%s-%s.%s.sig" % (base_prefix, signer_label, ext_lower)
                else:
                    sig_name = "%s-%s.sig" % (base_prefix, signer_label)
                zf.write(str(sig_src), "%s/%s" % (folder, sig_name))

    zip_name = "signatures_%s_%s.zip" % (token[:8], datetime.now().strftime("%Y%m%d_%H%M"))
    return send_file(tmp_path, mimetype="application/zip", as_attachment=True, download_name=zip_name)


@bp.route("/session/<token>/delete", methods=["POST"])
@login_required
def session_delete(token):
    sess = get_session_by_token(token)
    if not sess or not can_access_session(g.user, sess):
        abort(403)

    db = get_db()
    session_dir = UPLOAD_DIR / token
    if session_dir.exists():
        shutil.rmtree(str(session_dir), ignore_errors=True)

    db.execute("DELETE FROM sessions WHERE id = ?", (sess["id"],))
    db.commit()
    flash("Сессия «%s» удалена" % sess["title"], "success")
    return redirect(url_for("sessions.dashboard"))
