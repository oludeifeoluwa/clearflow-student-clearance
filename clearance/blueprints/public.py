"""Public pages: home, certificate verification."""
import re

from flask import Blueprint, g, redirect, render_template, request, url_for

from ..extensions import db
from ..models import Certificate, ClearanceCategory, Office
from ..security import audit, home_for
from ..services import qr_svg, seal_intact

bp = Blueprint("public", __name__)


@bp.route("/")
def home():
    if g.user:
        return redirect(home_for(g.user))
    categories = ClearanceCategory.query.filter_by(is_active=True).order_by(ClearanceCategory.name).all()
    offices = Office.query.filter_by(is_active=True).order_by(Office.id).all()
    demo_qr = qr_svg(url_for("public.verify", _external=True))
    return render_template("public/home.html", categories=categories, offices=offices, demo_qr=demo_qr)


@bp.route("/verify")
def verify():
    number = (request.args.get("number") or "").strip()
    code = (request.args.get("code") or "").strip().upper()
    digest = (request.args.get("h") or "").strip().lower()
    if re.fullmatch(r"[0-9a-fA-F]{64}", number):  # a full seal pasted into the number box
        digest, number = number.lower(), ""
    number = number.upper()
    cert, result = None, None
    if number or code or digest:
        if digest:
            cert = Certificate.query.filter_by(digest=digest).first()
            ok = cert is not None
        else:
            cert = Certificate.query.filter_by(number=number).first()
            ok = cert is not None and cert.verification_code == code
        if not ok:
            result = "invalid"
            cert = None
        elif cert.is_revoked:
            result = "revoked"
        elif not seal_intact(cert):
            result = "altered"
        else:
            result = "valid"
            cert.verify_count += 1
        audit("certificate.verify", "certificate", cert.number if cert else (number or digest[:12]), result)
        db.session.commit()
    return render_template("public/verify.html", cert=cert, result=result, number=number or digest, code=code)
