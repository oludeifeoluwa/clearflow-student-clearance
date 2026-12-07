"""Online Student Clearance System — application factory."""
import os
import shutil
import sqlite3
from datetime import datetime

import click
from flask import Flask, g, render_template, request, url_for
from markupsafe import Markup, escape

from .config import Config, INSTANCE_DIR
from .extensions import db


def create_app(config_class=Config):
    app = Flask(__name__, instance_path=INSTANCE_DIR)
    app.config.from_object(config_class)
    if os.environ.get("BEHIND_PROXY", "0") == "1":
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    for key in ("UPLOAD_FOLDER", "BACKUP_FOLDER", "OUTBOX_FOLDER"):
        os.makedirs(app.config[key], exist_ok=True)
    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)

    from . import models  # noqa: F401  (register tables)
    from .security import check_csrf, csrf_token, load_current_user, set_security_headers
    from .blueprints import account, admin, auth, officer, public, student

    app.register_blueprint(public.bp)
    app.register_blueprint(account.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(student.bp)
    app.register_blueprint(officer.bp)
    app.register_blueprint(admin.bp)

    @app.before_request
    def _before():
        load_current_user()
        check_csrf()

    app.after_request(set_security_headers)

    # ------------------------------------------------------------ template helpers
    from .models import Notification, Setting
    from .ui import ICONS, STATUS_LABELS, office_icon

    @app.context_processor
    def _inject():
        unread = 0
        if g.get("user"):
            unread = Notification.query.filter_by(user_id=g.user.id, is_read=False).count()
        return {
            "csrf_token": csrf_token,
            "unread_count": unread,
            "institution": Setting.get("institution_name"),
            "institution_motto": Setting.get("institution_motto"),
            "current_session": Setting.get("current_session"),
            "product": Setting.get("product_name"),
            "support_email": Setting.get("support_email"),
            "sla_hours": int(Setting.get("sla_hours") or 48),
            "office_icon": office_icon,
            "now": datetime.now(),
        }

    @app.template_global()
    def asset(filename):
        """Static URL with a version stamp so browsers pick up changes immediately."""
        try:
            v = int(os.path.getmtime(os.path.join(app.static_folder, filename)))
        except OSError:
            v = 0
        return url_for("static", filename=filename, v=v)

    @app.template_global()
    def csrf_field():
        return Markup(f'<input type="hidden" name="csrf_token" value="{csrf_token()}">')

    @app.template_global()
    def icon(name, size=18, cls=""):
        path = ICONS.get(name, ICONS["dot"])
        return Markup(
            f'<svg class="icon {cls}" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" '
            f'aria-hidden="true">{path}</svg>')

    @app.template_filter("status_label")
    def _status_label(value):
        return STATUS_LABELS.get(value, value.replace("_", " ").title())

    @app.template_filter("person")
    def _person(name):
        """Display names typed in all lower or all upper case in title case."""
        name = name or ""
        return name.title() if name.islower() or name.isupper() else name

    @app.template_filter("tone")
    def _tone(seed):
        """A stable avatar colour (0-5) for a person, so the same student always looks the same."""
        return sum(ord(c) for c in str(seed or "")) % 6

    @app.template_global()
    def avatar(user, cls="", style=""):
        """A round avatar: the person's photo if they have one, otherwise their initials."""
        if user is None:
            return ""
        tone = _tone(user.full_name)
        attrs = f' style="{escape(style)}"' if style else ""
        if user.photo_version:
            src = url_for("account.photo", uid=user.id, v=user.photo_version)
            return Markup(f'<span class="avatar has-photo {escape(cls)}"{attrs}>'
                          f'<img src="{src}" alt="" loading="lazy" decoding="async"></span>')
        return Markup(f'<span class="avatar tone-{tone} {escape(cls)}"{attrs}>{escape(user.initials)}</span>')

    @app.template_filter("dt")
    def _dt(value, fmt="%d %b %Y, %H:%M"):
        return value.strftime(fmt) if value else "—"

    @app.template_filter("d")
    def _d(value):
        return value.strftime("%d %b %Y") if value else "—"

    @app.template_filter("ago")
    def _ago(value):
        if not value:
            return "—"
        secs = (datetime.now() - value).total_seconds()
        for limit, div, unit in ((60, 1, "s"), (3600, 60, "m"), (86400, 3600, "h"), (604800, 86400, "d")):
            if secs < limit:
                return "just now" if unit == "s" else f"{int(secs // div)}{unit} ago"
        return value.strftime("%d %b %Y")

    # ------------------------------------------------------------ errors
    def _error(code, title, message):
        return render_template("shared/error.html", code=code, title=title, message=message), code

    app.register_error_handler(400, lambda e: _error(400, "Bad request", e.description))
    app.register_error_handler(403, lambda e: _error(403, "Access denied",
                                                     "Your account doesn't have permission to view this page."))
    app.register_error_handler(404, lambda e: _error(404, "Page not found",
                                                     "The page you were looking for doesn't exist or has moved."))
    app.register_error_handler(413, lambda e: _error(413, "File too large",
                                                     f"Uploads must be {app.config['MAX_UPLOAD_MB']} MB or smaller."))

    @app.errorhandler(500)
    def _500(e):
        db.session.rollback()
        return _error(500, "Something went wrong", "The error has been logged. Please try again shortly.")

    # ------------------------------------------------------------ CLI
    @app.cli.command("init-db")
    @click.option("--demo/--no-demo", default=True, help="Load demo faculties, offices and users.")
    def init_db(demo):
        """Create tables (and optional demo data)."""
        db.create_all()
        from .branding import apply_branding
        n = apply_branding()
        if n:
            click.echo(f"Branding updated ({n} values).")
        if demo:
            from .seed import seed_demo
            seed_demo()
        click.echo("Database ready.")

    @app.cli.command("seed-sample-activity")
    def seed_sample_activity():
        """Create sample clearance applications for a local demo (never runs automatically)."""
        from .demo import seed_activity
        seed_activity(app)
        click.echo("Sample applications created.")

    @app.cli.command("backup")
    def backup_cmd():
        """Create a timestamped database backup."""
        click.echo(f"Backup written to {make_backup(app)}")

    @app.cli.command("restore")
    @click.argument("filename")
    def restore_cmd(filename):
        """Restore the SQLite database from a backup file in instance/backups."""
        restore_backup(app, filename)
        click.echo("Database restored.")

    with app.app_context():
        db.create_all()
        if not app.config.get("TESTING") and models.User.query.count() == 0:
            from .seed import seed_demo
            seed_demo()

    return app


def _sqlite_path(app):
    uri = app.config["SQLALCHEMY_DATABASE_URI"]
    if not uri.startswith("sqlite:///"):
        return None
    return uri.replace("sqlite:///", "", 1)


def make_backup(app):
    """Consistent online backup for SQLite. For PostgreSQL/MySQL use pg_dump/mysqldump."""
    src = _sqlite_path(app)
    if not src:
        raise RuntimeError("Built-in backups support SQLite; use pg_dump / mysqldump for server databases.")
    name = f"clearance-{datetime.now():%Y%m%d-%H%M%S}.db"
    dest = os.path.join(app.config["BACKUP_FOLDER"], name)
    with sqlite3.connect(src) as source, sqlite3.connect(dest) as target:
        source.backup(target)
    # Uploaded documents are backed up alongside the database
    shutil.make_archive(dest[:-3] + "-uploads", "zip", app.config["UPLOAD_FOLDER"])
    return dest


def restore_backup(app, filename):
    src = os.path.join(app.config["BACKUP_FOLDER"], os.path.basename(filename))
    dest = _sqlite_path(app)
    if not dest or not os.path.exists(src):
        raise RuntimeError("Backup not found.")
    db.session.remove()
    db.engine.dispose()
    with sqlite3.connect(src) as source, sqlite3.connect(dest) as target:
        source.backup(target)
    archive = src[:-3] + "-uploads.zip"
    if os.path.exists(archive):
        shutil.unpack_archive(archive, app.config["UPLOAD_FOLDER"])
