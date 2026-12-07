"""Clearance officer workspace: split-view queue + inspection, records, history."""
from datetime import datetime, timedelta

from flask import (Blueprint, abort, flash, g, redirect, render_template, request,
                   url_for)
from sqlalchemy import or_

from ..extensions import db
from ..models import (Announcement, ClearanceDecision, ClearanceRequest, DecisionLog,
                      InstitutionalRecord, Setting, Student, User)
from ..security import roles_required
from ..services import WorkflowError, decide, officer_can_act, officer_decisions_query

bp = Blueprint("officer", __name__, url_prefix="/officer")


def _require_office():
    if not g.user.office:
        abort(403, description="You are not assigned to a clearance office yet.")


def _search(query, q):
    if not q:
        return query
    like = f"%{q}%"
    return query.join(User, Student.user_id == User.id).filter(
        or_(Student.matric_no.ilike(like), User.full_name.ilike(like), ClearanceRequest.reference.ilike(like)))


def _workspace(selected=None):
    """Context for the split view: stats, the pending list and the selected request."""
    base = officer_decisions_query(g.user)
    pending = base.filter(ClearanceDecision.status == "pending")
    today = datetime.combine(datetime.now().date(), datetime.min.time())
    sla = int(Setting.get("sla_hours") or 48)
    stats = {
        "pending": pending.count(),
        "overdue": pending.filter(ClearanceDecision.activated_at < datetime.now() - timedelta(hours=sla)).count(),
        "approved_today": base.filter(ClearanceDecision.status == "approved", ClearanceDecision.decided_at >= today).count(),
        "flagged": base.filter(ClearanceDecision.status == "rejected",
                               ClearanceRequest.status == "action_required").count(),
    }
    q = request.args.get("q", "").strip()
    page = _search(pending, q).order_by(ClearanceDecision.activated_at.asc()).paginate(per_page=6, error_out=False)
    if selected is None and page.items:
        selected = page.items[0]
    ctx = {"stats": stats, "page": page, "q": q, "d": selected, "now_dt": datetime.now(), "sla": sla}
    if selected is not None:
        req = selected.request
        ctx.update(
            req=req,
            history=(DecisionLog.query.join(ClearanceDecision).filter(ClearanceDecision.request_id == req.id)
                     .order_by(DecisionLog.created_at.desc()).all()),
            registry_ok=InstitutionalRecord.query.filter_by(matric_no=req.student.matric_no, status="active").first() is not None,
        )
    return ctx


@bp.route("/")
@roles_required("officer")
def dashboard():
    if not g.user.office:
        return render_template("officer/unassigned.html")
    announcements = (Announcement.query.filter(Announcement.is_active.is_(True),
                                               Announcement.audience.in_(["all", "officer"]))
                     .order_by(Announcement.created_at.desc()).limit(2).all())
    return render_template("officer/workspace.html", announcements=announcements, **_workspace())


@bp.route("/review/<int:decision_id>", methods=["GET", "POST"])
@roles_required("officer")
def review(decision_id):
    _require_office()
    decision = db.get_or_404(ClearanceDecision, decision_id)
    if not officer_can_act(g.user, decision) or decision.status == "waiting":
        abort(404)
    req = decision.request
    if request.method == "POST":
        try:
            decide(decision, g.user, request.form.get("action"), request.form.get("comment"),
                   request.form.getlist("missing"))
            db.session.commit()
            verb = {"approved": "cleared", "rejected": "sent back to"}.get(decision.status, decision.status)
            if decision.reupload_requested:
                flash(f"Re-upload requested from {req.student.user.full_name}.", "warning")
            else:
                flash(f"{req.student.user.full_name} {verb} {'for' if decision.status == 'approved' else ''} "
                      f"{decision.office.name}.".replace("  ", " "), "success")
            return redirect(url_for("officer.dashboard"))
        except WorkflowError as e:
            db.session.rollback()
            flash(str(e), "danger")
    return render_template("officer/workspace.html", announcements=[], **_workspace(decision))


@bp.route("/records")
@roles_required("officer")
def queue():
    _require_office()
    status = request.args.get("status", "all")
    q = request.args.get("q", "").strip()
    query = officer_decisions_query(g.user)
    if status in ("pending", "approved", "rejected"):
        query = query.filter(ClearanceDecision.status == status)
    else:
        query = query.filter(ClearanceDecision.status != "waiting")
    order = ClearanceDecision.activated_at.asc() if status == "pending" else ClearanceDecision.decided_at.desc()
    page = _search(query, q).order_by(order).paginate(per_page=20, error_out=False)
    counts = {s: officer_decisions_query(g.user).filter(ClearanceDecision.status == s).count()
              for s in ("pending", "approved", "rejected")}
    return render_template("officer/queue.html", page=page, status=status, q=q, counts=counts,
                           now_dt=datetime.now())


@bp.route("/history")
@roles_required("officer")
def history():
    _require_office()
    logs = (DecisionLog.query.filter(DecisionLog.actor_id == g.user.id,
                                     DecisionLog.action.in_(["approved", "rejected", "reupload"]))
            .order_by(DecisionLog.created_at.desc()))
    page = logs.paginate(per_page=25, error_out=False)
    return render_template("officer/history.html", page=page)
