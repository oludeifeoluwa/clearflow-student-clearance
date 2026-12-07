"""Application configuration.

Every value can be overridden with an environment variable so the same code
runs on a laptop (SQLite) and in production (PostgreSQL / MySQL behind HTTPS).
"""
import os
from datetime import timedelta

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")


def _database_url():
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        return "sqlite:///" + os.path.join(INSTANCE_DIR, "clearance.db")
    # Render hands out postgres:// URLs; SQLAlchemy + psycopg 3 needs postgresql+psycopg://
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me-in-production")

    # Database: SQLite by default; set DATABASE_URL for PostgreSQL/MySQL, e.g.
    #   postgresql+psycopg://user:pass@host/clearance
    #   mysql+pymysql://user:pass@host/clearance
    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # Uploads are stored outside the static folder and served only after an
    # authorisation check.
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", os.path.join(INSTANCE_DIR, "uploads"))
    BACKUP_FOLDER = os.environ.get("BACKUP_FOLDER", os.path.join(INSTANCE_DIR, "backups"))
    OUTBOX_FOLDER = os.path.join(INSTANCE_DIR, "outbox")
    MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", 5))
    MAX_CONTENT_LENGTH = (MAX_UPLOAD_MB + 1) * 1024 * 1024
    ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg"}

    # Sessions
    SESSION_TIMEOUT_MINUTES = int(os.environ.get("SESSION_TIMEOUT_MINUTES", 30))
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "0") == "1"

    # Login protection
    MAX_FAILED_LOGINS = 5
    LOCKOUT_MINUTES = 15
    PASSWORD_RESET_MAX_AGE = 3600  # seconds
    EMAIL_CONFIRM_MAX_AGE = 3 * 24 * 3600  # seconds

    # Email. Brevo's HTTPS API is preferred: Render's free plan blocks SMTP ports (25, 465, 587).
    # With neither BREVO_API_KEY nor MAIL_SERVER set, mail is written to instance/outbox only.
    BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "").strip()
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "").strip()
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD")
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "1") == "1"
    MAIL_FROM = os.environ.get("MAIL_FROM") or os.environ.get("MAIL_USERNAME") or "clearance@university.edu"
    MAIL_FROM_NAME = os.environ.get("MAIL_FROM_NAME", "MTU e-Clearance")

    # Public address used in emailed links, e.g. https://clearance.mtu.edu.ng. Never taken from the
    # request, whose Host header can be forged. Render sets RENDER_EXTERNAL_URL itself.
    SITE_URL = (os.environ.get("SITE_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")

    INSTITUTION_NAME = os.environ.get("INSTITUTION_NAME", "Mountain Top University")
    # Lets init-db create demo accounts, whose password is public. Never enable on a real site.
    DEMO_MODE = os.environ.get("DEMO_MODE", "0") == "1"
    PREFERRED_URL_SCHEME = os.environ.get("PREFERRED_URL_SCHEME", "http")


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "test"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    WTF_CSRF_ENABLED = False
    CSRF_ENABLED = False
