"""Pages shared by every signed-in role: notifications, password, secure document access."""
import io
import os
from datetime import datetime

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template,
                   request, send_file, send_from_directory, url_for)

from ..extensions import db
from ..models import Document, Notification, ProfilePhoto, User
from ..security import audit, login_required, password_problems
from ..services import WorkflowError, officer_decisions_query, process_photo

bp = Blueprint("account", __name__)


@bp.route("/notifications")
@login_required
def notifications():
    items = (Notification.query.filter_by(user_id=g.user.id)
             .order_by(Notification.created_at.desc()).limit(200).all())
    return render_template("shared/notifications.html", items=items)


@bp.route("/notifications/<int:nid>/open", methods=["POST"])
@login_required
def open_notification(nid):
    n = Notification.query.filter_by(id=nid, user_id=g.user.id).first_or_404()
    n.is_read = True
    db.session.commit()
    link = n.link if n.link.startswith("/") else url_for("account.notifications")
    return redirect(link)


@bp.route("/notifications/read-all", methods=["POST"])
@login_required
def read_all():
    Notification.query.filter_by(user_id=g.user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return redirect(url_for("account.notifications"))


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    error = None
    if request.method == "POST":
        current = request.form.get("current", "")
        new = request.form.get("password", "")
        probs = password_problems(new)
        if not g.user.check_password(current):
            error = "Your current password is incorrect."
        elif probs:
            error = "New password needs " + ", ".join(probs) + "."
        elif new != request.form.get("confirm"):
            error = "Passwords don't match."
        else:
            g.user.set_password(new)
            audit("auth.password_changed", "user", g.user.id)
            db.session.commit()
            from ..security import login_user
            login_user(g.user)  # refresh session fingerprint
            db.session.commit()
            flash("Password changed.", "success")
            return redirect(url_for("account.change_password"))
    return render_template("shared/password.html", error=error)


def _photo_return():
    """Back to the page the photo form sits on."""
    return url_for("student.profile") if g.user.role == "student" else url_for("account.change_password")


@bp.route("/account/photo", methods=["POST"])
@login_required
def upload_photo():
    try:
        data = process_photo(request.files.get("photo"))
    except WorkflowError as exc:
        flash(str(exc), "danger")
        return redirect(_photo_return())
    if g.user.photo:
        g.user.photo.content = data
        g.user.photo.updated_at = datetime.now()
    else:
        g.user.photo = ProfilePhoto(content=data)
    audit("profile.photo_updated", "user", g.user.id)
    db.session.commit()
    flash("Profile photo updated.", "success")
    return redirect(_photo_return())


@bp.route("/account/photo/remove", methods=["POST"])
@login_required
def remove_photo():
    if g.user.photo:
        g.user.photo = None
        audit("profile.photo_removed", "user", g.user.id)
        db.session.commit()
        flash("Profile photo removed.", "success")
    return redirect(_photo_return())


@bp.route("/account/photo/<int:uid>")
@login_required
def photo(uid):
    # Students see only their own photo; staff see everyone's (queues, user lists, reviews).
    if uid != g.user.id and g.user.role not in ("officer", "admin"):
        abort(403)
    user = db.get_or_404(User, uid)
    if not user.photo:
        abort(404)
    resp = send_file(io.BytesIO(user.photo.content), mimetype="image/jpeg", max_age=0)
    # URLs carry ?v=<version>, so each version can be cached privately for a year.
    resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"
    return resp


def can_view_document(user, doc):
    if user.role == "admin":
        return True
    if user.role == "student":
        return doc.owner_id == user.id
    if user.role == "officer":
        from ..models import ClearanceDecision
        return officer_decisions_query(user).filter(ClearanceDecision.request_id == doc.request_id).count() > 0
    return False


@bp.route("/documents/<int:doc_id>")
@login_required
def document(doc_id):
    doc = db.get_or_404(Document, doc_id)
    if not can_view_document(g.user, doc):
        audit("document.access_denied", "document", doc.id)
        db.session.commit()
        abort(403)
    if doc.content is not None:
        return send_file(io.BytesIO(doc.content), mimetype=doc.mime_type, download_name=doc.original_name,
                         as_attachment=request.args.get("download") == "1", max_age=0)
    # Legacy files stored on disk
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], doc.stored_name)
    if not os.path.exists(path):
        abort(404)
    return send_from_directory(current_app.config["UPLOAD_FOLDER"], doc.stored_name,
                               mimetype=doc.mime_type, download_name=doc.original_name,
                               as_attachment=request.args.get("download") == "1")
