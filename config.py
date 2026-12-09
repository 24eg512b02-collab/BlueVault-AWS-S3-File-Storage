"""Application settings.

Every secret or environment-specific value is read from environment variables
(or from a local .env file). Nothing sensitive is written in the source code.
"""
import os
from datetime import timedelta

from dotenv import load_dotenv

load_dotenv()

# Allowed file types, grouped by the label shown in the dashboard.
FILE_TYPES = {
    "Image": {"png", "jpg", "jpeg", "gif", "webp"},
    "PDF": {"pdf"},
    "Document": {"doc", "docx", "txt", "md"},
    "Spreadsheet": {"xls", "xlsx", "csv"},
    "Presentation": {"ppt", "pptx"},
    "Archive": {"zip"},
    "Data": {"json"},
}


def _bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        raise RuntimeError(f"{name} must be a whole number.")


class Config:
    # Flask
    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    DEBUG = _bool("FLASK_DEBUG", False)
    TRUST_PROXY = _bool("TRUST_PROXY", False)

    # Secure session cookies
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=60)

    # Login
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "").strip()
    ADMIN_PASSWORD_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()

    # AWS (boto3 finds AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY by itself,
    # or uses the IAM role when running on EC2)
    AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1").strip()
    S3_BUCKET_NAME = os.environ.get("S3_BUCKET_NAME", "").strip()

    # Limits
    MAX_UPLOAD_MB = _int("MAX_UPLOAD_MB", 10)
    MAX_FILES_PER_UPLOAD = 5
    STORAGE_QUOTA_MB = _int("STORAGE_QUOTA_MB", 100)
    PRESIGNED_URL_SECONDS = _int("PRESIGNED_URL_SECONDS", 300)
    # Whole request limit: all files together plus a little room for form data
    MAX_CONTENT_LENGTH = (MAX_UPLOAD_MB * MAX_FILES_PER_UPLOAD + 1) * 1024 * 1024

    ALLOWED_EXTENSIONS = frozenset().union(*FILE_TYPES.values())

    @classmethod
    def validate(cls):
        """Stop early with a clear message if something important is missing."""
        missing = [
            name
            for name in ("SECRET_KEY", "ADMIN_USERNAME", "ADMIN_PASSWORD_HASH", "S3_BUCKET_NAME")
            if not getattr(cls, name)
        ]
        if missing:
            raise RuntimeError(
                "Missing settings: " + ", ".join(missing) + ". "
                "Copy .env.example to .env and fill in the values."
            )
        if len(cls.SECRET_KEY) < 16:
            raise RuntimeError("SECRET_KEY is too short. Use at least 16 random characters.")
