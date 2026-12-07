"""Authentication, sessions, CSRF, role-based access control and auditing."""
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import (abort, current_app, flash, g, redirect, request, session,
                   url_for)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from .extensions import db
from .models import AuditLog, User

ROLE_HOME = {"student": "student.dashboard", "officer": "officer.dashboard", "admin": "admin.dashboard"}


# ---------------------------------------------------------------- sessions
def login_user(user):
    session.clear()
    session.permanent = True
    session["uid"] = user.id
    session["pw"] = user.password_hash[-12:]  # invalidates sessions on password change
    session["seen"] = datetime.now().timestamp()
    session["csrf"] = secrets.token_urlsafe(32)
    user.last_login_at = datetime.now()
    user.failed_logins = 0
    user.locked_until = None


def logout_user():
    session.clear()


def load_current_user():
    g.user = None
    uid = session.get("uid")
    if not uid:
        return
    user = db.session.get(User, uid)
    if user is None or not user.is_active or session.get("pw") != user.password_hash[-12:]:
        session.clear()
        return
    timeout = current_app.config["SESSION_TIMEOUT_MINUTES"] * 60
    last = session.get("seen", 0)
    if datetime.now().timestamp() - last > timeout:
        session.clear()
        flash("Your session expired after a period of inactivity. Please sign in again.", "warning")
        return
    session["seen"] = datetime.now().timestamp()
    g.user = user


def safe_path(target):
    """The target if it is a path on this site, otherwise None. Browsers read \\ as / and drop control
    characters, so both could hide a link to another site."""
    if (target and target.startswith("/") and not target.startswith("//")
            and "\\" not in target and target.isprintable()):
        return target
    return None


def home_for(user):
    return url_for(ROLE_HOME.get(user.role, "public.home"))


# ---------------------------------------------------------------- access control
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?") if request.method == "GET" else None))
        return view(*args, **kwargs)
    return wrapped


def roles_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user.role not in roles:
                audit("access.denied", "route", request.path)
                db.session.commit()
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


# ---------------------------------------------------------------- CSRF
def csrf_token():
    token = session.get("csrf")
    if not token:
        token = session["csrf"] = secrets.token_urlsafe(32)
    return token


def check_csrf():
    if not current_app.config.get("CSRF_ENABLED", True):
        return
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
            abort(400, description="Your form expired. Please refresh the page and try again.")


# ---------------------------------------------------------------- lockout
def is_locked(user):
    return user.locked_until is not None and user.locked_until > datetime.now()


def register_failed_login(user):
    user.failed_logins = (user.failed_logins or 0) + 1
    if user.failed_logins >= current_app.config["MAX_FAILED_LOGINS"]:
        user.locked_until = datetime.now() + timedelta(minutes=current_app.config["LOCKOUT_MINUTES"])
        user.failed_logins = 0


# ---------------------------------------------------------------- password reset
def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="password-reset")


def make_reset_token(user):
    # Including part of the hash makes the token single-use.
    return _serializer().dumps({"uid": user.id, "h": user.password_hash[-10:]})


def verify_reset_token(token):
    try:
        data = _serializer().loads(token, max_age=current_app.config["PASSWORD_RESET_MAX_AGE"])
    except (BadSignature, SignatureExpired):
        return None
    user = db.session.get(User, data.get("uid"))
    if user is None or user.password_hash[-10:] != data.get("h"):
        return None
    return user


def _email_serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="confirm-email")


def make_email_token(user):
    return _email_serializer().dumps({"uid": user.id, "email": user.email})


def email_token_matches(token, user):
    try:
        data = _email_serializer().loads(token, max_age=current_app.config["EMAIL_CONFIRM_MAX_AGE"])
    except (BadSignature, SignatureExpired):
        return False
    return data.get("uid") == user.id and data.get("email") == user.email


def password_problems(password):
    problems = []
    if len(password) < 8:
        problems.append("at least 8 characters")
    if not any(c.isdigit() for c in password):
        problems.append("a number")
    if not any(c.isalpha() for c in password):
        problems.append("a letter")
    return problems


# ---------------------------------------------------------------- audit
def audit(action, entity="", entity_id="", details="", user=None):
    actor = user or getattr(g, "user", None)
    try:
        ip = request.remote_addr  # ProxyFix has already applied X-Forwarded-For when BEHIND_PROXY is set
    except RuntimeError:
        ip = ""
    db.session.add(AuditLog(
        user_id=actor.id if actor else None, action=action, entity=entity,
        entity_id=str(entity_id or ""), details=details[:2000], ip_address=(ip or "")[:60],
    ))


def set_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; script-src 'self'; frame-ancestors 'self'; form-action 'self'",
    )
    if request.is_secure:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if g.get("user") is not None:
        response.headers.setdefault("Cache-Control", "no-store")
    return response
