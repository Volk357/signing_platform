"""
API-эндпоинты: файлы, подписи, страница подписания для экспертов.
"""

import uuid
import base64
import xml.etree.ElementTree as ET
from datetime import datetime

from flask import (
    Blueprint, render_template, request, jsonify, abort, send_file,
)

from config import UPLOAD_DIR
from database import get_db
from utils import (
    get_session_by_token, get_session_files, get_session_status,
    get_file_signatures, is_session_expired, format_expires,
    escape_html,
)

bp = Blueprint("api", __name__)


# =========================================================================
# Страница подписания для экспертов (без авторизации)
# =========================================================================

@bp.route("/sign/<token>")
def expert_sign(token):
    sess = get_session_by_token(token)
    if not sess:
        abort(404)

    if is_session_expired(sess):
        return render_template(
            "closed.html", session=sess,
            reason="expired", expires_at=format_expires(sess),
        )

    if not sess["is_active"]:
        return render_template("closed.html", session=sess, reason="closed")

    status = get_session_status(sess["id"])
    files = get_session_files(sess["id"])
    return render_template("sign.html", session=sess, status=status, files=files)


# =========================================================================
# Файлы
# =========================================================================

def _get_file_with_session(file_id):
    """Получить файл с данными сессии."""
    db = get_db()
    return db.execute(
        "SELECT f.*, s.token, s.is_active, s.expires_at FROM files f "
        "JOIN sessions s ON f.session_id = s.id "
        "WHERE f.id = ?", (file_id,)
    ).fetchone()


@bp.route("/api/file/<int:file_id>/content")
def file_content(file_id):
    f = _get_file_with_session(file_id)
    if not f:
        abort(404)
    filepath = UPLOAD_DIR / f["token"] / f["stored_name"]
    if not filepath.exists():
        abort(404)
    return send_file(str(filepath), mimetype="application/octet-stream")


@bp.route("/api/file/<int:file_id>/preview")
def file_preview(file_id):
    f = _get_file_with_session(file_id)
    if not f:
        abort(404)
    filepath = UPLOAD_DIR / f["token"] / f["stored_name"]
    if not filepath.exists():
        abort(404)
    ext = f["original_name"].rsplit(".", 1)[-1].lower() if "." in f["original_name"] else ""
    mime = {"pdf": "application/pdf", "xml": "application/xml"}.get(ext, "application/octet-stream")
    return send_file(str(filepath), mimetype=mime, as_attachment=False, download_name=f["original_name"])


@bp.route("/api/file/<int:file_id>/preview_xml")
def file_preview_xml(file_id):
    """Человекочитаемый просмотр XML-файла экспертизы."""
    f = _get_file_with_session(file_id)
    if not f:
        abort(404)
    filepath = UPLOAD_DIR / f["token"] / f["stored_name"]
    if not filepath.exists():
        abort(404)

    try:
        tree = ET.parse(str(filepath))
        root = tree.getroot()
    except ET.ParseError:
        return "<p style='color:red;'>Ошибка: не удалось разобрать XML-файл</p>", 400

    return _render_expertise_xml(root)


# =========================================================================
# Подписи
# =========================================================================

@bp.route("/api/file/<int:file_id>/upload_sig", methods=["POST"])
def upload_signature(file_id):
    db = get_db()
    f = _get_file_with_session(file_id)
    if not f:
        return jsonify({"error": "Файл не найден"}), 404
    if not f["is_active"]:
        return jsonify({"error": "Сессия закрыта"}), 403

    # Проверяем срок
    expires_at = f["expires_at"] if f["expires_at"] else ""
    if expires_at:
        try:
            exp_dt = datetime.strptime(expires_at, "%d.%m.%Y %H:%M")
            if datetime.now() > exp_dt:
                return jsonify({"error": "Срок ссылки истёк. Обратитесь к секретарю."}), 403
        except ValueError:
            pass

    data = request.get_json()
    if not data or "signature" not in data:
        return jsonify({"error": "Нет данных подписи"}), 400

    try:
        sig_bytes = base64.b64decode(data["signature"])
    except Exception:
        return jsonify({"error": "Невалидная подпись (base64)"}), 400

    if len(sig_bytes) < 100:
        return jsonify({"error": "Подпись слишком короткая"}), 400

    signer_cn = data.get("signer_cn", "")
    signer_org = data.get("signer_org", "")
    signer_thumbprint = data.get("signer_thumbprint", "")
    signer_serial = data.get("signer_serial", "")
    signer_valid_to = data.get("signer_valid_to", "")
    is_secretary = 1 if data.get("is_secretary") else 0

    existing = db.execute(
        "SELECT id FROM signatures WHERE file_id = ? AND signer_thumbprint = ?",
        (file_id, signer_thumbprint),
    ).fetchone()
    if existing and signer_thumbprint:
        return jsonify({"error": "Этот сертификат уже подписал данный файл"}), 409

    session_dir = UPLOAD_DIR / f["token"]
    sig_name = "%s_%s.sig" % (uuid.uuid4().hex[:8], f["stored_name"])
    sig_path = session_dir / sig_name
    with open(str(sig_path), "wb") as sf:
        sf.write(sig_bytes)

    now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
    db.execute(
        "INSERT INTO signatures (file_id, signer_cn, signer_org, signer_thumbprint, "
        "signer_serial, signer_valid_to, sig_stored_name, signed_at, is_secretary) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (file_id, signer_cn, signer_org, signer_thumbprint,
         signer_serial, signer_valid_to, sig_name, now, is_secretary),
    )
    db.commit()
    return jsonify({"ok": True, "signed_at": now, "signer": signer_cn})


@bp.route("/api/session/<token>/delete_last_sig", methods=["POST"])
def delete_last_signature(token):
    """Удалить все подписи конкретного сертификата в сессии."""
    sess = get_session_by_token(token)
    if not sess:
        return jsonify({"error": "Сессия не найдена"}), 404
    if not sess["is_active"]:
        return jsonify({"error": "Сессия закрыта"}), 403

    data = request.get_json()
    if not data or "signer_thumbprint" not in data:
        return jsonify({"error": "Не указан thumbprint сертификата"}), 400

    thumbprint = data["signer_thumbprint"]
    db = get_db()

    sigs = db.execute(
        "SELECT sig.id, sig.sig_stored_name, sig.signer_cn, sig.file_id "
        "FROM signatures sig "
        "JOIN files f ON sig.file_id = f.id "
        "WHERE f.session_id = ? AND sig.signer_thumbprint = ? "
        "ORDER BY sig.id DESC",
        (sess["id"], thumbprint),
    ).fetchall()

    if not sigs:
        return jsonify({"error": "Подписи от этого сертификата не найдены"}), 404

    session_dir = UPLOAD_DIR / token
    deleted = 0
    for sig in sigs:
        sig_path = session_dir / sig["sig_stored_name"]
        if sig_path.exists():
            sig_path.unlink()
        db.execute("DELETE FROM signatures WHERE id = ?", (sig["id"],))
        deleted += 1

    db.commit()
    signer_name = sigs[0]["signer_cn"] if sigs else ""
    return jsonify({"ok": True, "deleted": deleted, "signer": signer_name})


@bp.route("/api/session/<token>/status")
def session_status(token):
    sess = get_session_by_token(token)
    if not sess:
        return jsonify({"error": "not found"}), 404
    return jsonify(get_session_status(sess["id"]))


# =========================================================================
# XML-рендер (вспомогательное)
# =========================================================================

def _render_expertise_xml(root):
    """Рендер XML экспертизы в HTML."""
    _h = escape_html

    def ft(el, path, default="—"):
        if el is None:
            return default
        node = el.find(path)
        if node is not None and node.text:
            return node.text.strip()
        return default

    def fmt_date(raw):
        if not raw or raw == "—":
            return "—"
        try:
            dt = datetime.strptime(raw[:10], "%Y-%m-%d")
            return dt.strftime("%d.%m.%Y")
        except (ValueError, IndexError):
            return raw

    exp = root.find("Expertise")
    if exp is None:
        return "<p>XML не содержит данных экспертизы.</p>"

    ew = exp.find("Ew")

    doc_num = ft(ew, "DocNumber")
    doc_date = fmt_date(ft(ew, "DocDate"))
    gkz = ft(exp, "GKZ")
    mineral = ft(exp, "MineralCategory/Name")
    order_num = ft(ew, "OrderNumber")
    order_date = fmt_date(ft(ew, "OrderDate"))
    calc_method = ft(ew, "CalcMethod")
    lifetime = ft(ew, "ApprovedLifetime")

    org = exp.find("SubsoilOrg")
    org_name = ft(org, "Name")
    org_full = ft(org, "FullName")
    org_inn = ft(org, "INN")

    signers_rows = ""
    for s in exp.findall(".//EZExpertiseSigner"):
        fio = ft(s, "FIO")
        pos = ft(s, "Position/Name")
        signers_rows += "<tr><td>%s</td><td>%s</td></tr>" % (_h(fio), _h(pos))

    fields_html = ""
    for fv in (ew.findall("FieldVersions/EWFieldVersion") if ew is not None else []):
        fname = ft(fv, "Name")
        region = ft(fv, "Region/Name")

        for av in fv.findall("AreaVersions/EWAreaVersion"):
            aname = ft(av, "Name")
            place = ft(av, "Place").replace("\n", " ").strip()
            lt = ft(av, "Lifetime")
            wells = ft(av, "Wells")
            wtype = ft(av, "WaterCategory/Name")

            for aq in av.findall("AquiferVersions/EWAquiferVersion"):
                aq_name = ft(aq, "Aquifer/Name")
                aq_index = ft(aq, "Aquifer/Index")

                for iv in aq.findall("IntervalVersions/EWIntervalVersion"):
                    purpose_text = ft(iv, "Purpose/Name")
                    min_from = ft(iv, "MineralizationFrom")
                    min_to = ft(iv, "MineralizationTo")
                    prot_num = ft(iv, "ProtocolNumber")
                    prot_date = fmt_date(ft(iv, "DateApproved"))

                    cats_rows = ""
                    for cv in iv.findall("CategoryVersions/EWCategoryVersion"):
                        cn = ft(cv, "CategoryType/Name")
                        res = ft(cv, "Resource")
                        wo = ft(cv, "WriteoffRes")
                        ib = ft(cv, "IsBalance")
                        bal = "балансовые" if ib == "true" else "забалансовые"
                        cats_rows += "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                            _h(cn), _h(res), _h(wo), bal)

                    min_str = ""
                    if min_from != "—" and min_to != "—":
                        min_str = "%s — %s мг/дм³" % (_h(min_from), _h(min_to))
                    else:
                        min_str = "—"

                    fields_html += """
                    <div class="xml-block">
                        <h4>Месторождение: %s</h4>
                        <table class="xml-tbl">
                            <tr><td class="xl">Участок</td><td>%s</td></tr>
                            <tr><td class="xl">Регион</td><td>%s</td></tr>
                            <tr><td class="xl">Местоположение</td><td>%s</td></tr>
                            <tr><td class="xl">Водоносный комплекс</td><td>%s (%s)</td></tr>
                            <tr><td class="xl">Тип вод</td><td>%s</td></tr>
                            <tr><td class="xl">Назначение</td><td>%s</td></tr>
                            <tr><td class="xl">Минерализация</td><td>%s</td></tr>
                            <tr><td class="xl">Скважин</td><td>%s</td></tr>
                            <tr><td class="xl">Срок эксплуатации</td><td>%s лет</td></tr>
                            <tr><td class="xl">Предыдущий протокол</td><td>№ %s от %s</td></tr>
                        </table>
                        <h5>Запасы (тыс. м³/сут)</h5>
                        <table class="xml-tbl xb">
                            <tr class="xh"><th>Категория</th><th>Утверждаемые</th><th>Списываемые</th><th>Тип</th></tr>
                            %s
                        </table>
                    </div>
                    """ % (
                        _h(fname), _h(aname), _h(region), _h(place),
                        _h(aq_name), _h(aq_index), _h(wtype), _h(purpose_text),
                        min_str, _h(wells), _h(lt), _h(prot_num), prot_date,
                        cats_rows,
                    )

    wells_html = ""
    dists = ew.findall("DistributionVersions/EWDistributionVersion") if ew is not None else []
    if dists:
        wr = ""
        for d in dists:
            wr += "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                _h(ft(d, "Cluster")), _h(ft(d, "Well")),
                _h(ft(d, "ApprovedLoad")), _h(ft(d, "MaxLoad")),
                _h(ft(d, "WellType/Name")))
        wells_html = """
        <div class="xml-block">
            <h4>Распределение нагрузок по скважинам</h4>
            <table class="xml-tbl xb">
                <tr class="xh"><th>Куст</th><th>Скважина</th><th>Нагрузка, м³/сут</th><th>Макс., м³/сут</th><th>Тип</th></tr>
                %s
            </table>
        </div>""" % wr

    html = """<!DOCTYPE html><html><head><meta charset="utf-8">
    <style>
        body{font-family:Arial,sans-serif;margin:0;padding:20px;line-height:1.6;color:#333;background:#fff;}
        h3{color:#2B579A;border-bottom:2px solid #2B579A;padding-bottom:8px;margin-top:0;}
        h4{color:#2B579A;margin:16px 0 8px;}
        h5{color:#555;margin:12px 0 6px;}
        .xml-block{background:#f8f9fa;border:1px solid #e0e0e0;border-radius:6px;padding:12px 16px;margin:12px 0;}
        .xml-tbl{width:100%%;border-collapse:collapse;margin:4px 0;}
        .xml-tbl td,.xml-tbl th{padding:6px 10px;text-align:left;vertical-align:top;}
        .xl{color:#777;white-space:nowrap;width:200px;font-size:13px;}
        .xb td,.xb th{border:1px solid #ddd;}
        .xh{background:#2B579A;color:#fff;}
        .xh th{font-weight:600;font-size:13px;}
        .badge{display:inline-block;background:#e8f4fd;color:#2B579A;padding:2px 8px;border-radius:4px;font-size:13px;font-weight:600;}
    </style></head><body>
        <h3>Выписка из заключения государственной экспертизы</h3>
        <div class="xml-block">
            <h4>Реквизиты</h4>
            <table class="xml-tbl">
                <tr><td class="xl">Номер заключения</td><td><span class="badge">%(doc_num)s</span></td></tr>
                <tr><td class="xl">Дата заключения</td><td>%(doc_date)s</td></tr>
                <tr><td class="xl">Организация</td><td>%(gkz)s</td></tr>
                <tr><td class="xl">Полезное ископаемое</td><td>%(mineral)s</td></tr>
                <tr><td class="xl">Метод подсчёта</td><td>%(calc_method)s</td></tr>
                <tr><td class="xl">Срок эксплуатации</td><td>%(lifetime)s</td></tr>
                <tr><td class="xl">Приказ о комиссии</td><td>№ %(order_num)s от %(order_date)s</td></tr>
            </table>
        </div>
        <div class="xml-block">
            <h4>Недропользователь</h4>
            <table class="xml-tbl">
                <tr><td class="xl">Наименование</td><td>%(org_name)s</td></tr>
                <tr><td class="xl">Полное наименование</td><td>%(org_full)s</td></tr>
                <tr><td class="xl">ИНН</td><td>%(org_inn)s</td></tr>
            </table>
        </div>
        <div class="xml-block">
            <h4>Экспертная комиссия</h4>
            <table class="xml-tbl xb">
                <tr class="xh"><th>ФИО</th><th>Должность</th></tr>
                %(signers_rows)s
            </table>
        </div>
        %(fields_html)s
        %(wells_html)s
    </body></html>""" % {
        "doc_num": _h(doc_num), "doc_date": doc_date, "gkz": _h(gkz),
        "mineral": _h(mineral), "calc_method": _h(calc_method),
        "lifetime": _h(lifetime), "order_num": _h(order_num), "order_date": order_date,
        "org_name": _h(org_name), "org_full": _h(org_full), "org_inn": _h(org_inn),
        "signers_rows": signers_rows, "fields_html": fields_html, "wells_html": wells_html,
    }
    return html
