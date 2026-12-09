"""BlueVault - a small cloud file storage app built with Flask and AWS S3.

Browser  ->  Flask (login, validation)  ->  Amazon S3 (private bucket)
Downloads use short-lived presigned URLs, so the bucket never has to be public.
"""
import hmac
import logging
import mimetypes
import os
import re
import secrets
import time
from datetime import datetime, timezone
from functools import wraps

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
from flask import (
    Flask, flash, jsonify, redirect, render_template, request, session, url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash
from werkzeug.utils import secure_filename

from config import FILE_TYPES, Config

Config.validate()

app = Flask(__name__)
app.config.from_object(Config)
if Config.TRUST_PROXY:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

MB = 1024 * 1024

# One S3 client for the whole app. Credentials come from environment variables
# or from the IAM role attached to the EC2 instance - never from this file.
s3 = boto3.client(
    "s3",
    region_name=Config.AWS_REGION,
    config=BotoConfig(
        signature_version="s3v4",
        retries={"max_attempts": 3, "mode": "standard"},
        connect_timeout=5,
        read_timeout=20,
    ),
)

# Each user's files live under their own "folder" (prefix) in the bucket.
USER_FOLDER = re.sub(r"[^A-Za-z0-9_.-]", "_", Config.ADMIN_USERNAME)
KEY_PREFIX = f"users/{USER_FOLDER}/"

# File names we create are limited to these characters, which keeps S3 keys
# and download headers safe.
SAFE_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,255}$")
VIEWABLE = {"pdf", "png", "jpg", "jpeg", "gif", "webp", "txt"}


# ----------------------------------------------------------------------------
# Security: CSRF token, headers, login protection
# ----------------------------------------------------------------------------
def get_csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = get_csrf_token


@app.before_request
def csrf_protect():
    """Every state-changing request must carry the session's CSRF token."""
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
            if request.path.startswith("/api/"):
                return jsonify(error="Security check failed. Refresh the page and try again."), 400
            flash("Your session expired. Please try again.", "danger")
            return redirect(url_for("login"))


CSP = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
    "font-src 'self' https://cdn.jsdelivr.net https://fonts.gstatic.com; "
    "img-src 'self' data:; connect-src 'self'; "
    "frame-ancestors 'none'; form-action 'self'; base-uri 'self'"
)


@app.after_request
def security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Content-Security-Policy"] = CSP
    if request.path.startswith("/api/") or request.path in {"/dashboard", "/login"}:
        resp.headers["Cache-Control"] = "no-store"
    return resp


# Basic brute-force protection: 5 wrong passwords = 5 minute pause (per IP).
MAX_ATTEMPTS = 5
LOCK_SECONDS = 300
_failed = {}


def is_locked(ip):
    record = _failed.get(ip)
    if not record:
        return False
    if time.time() - record[1] > LOCK_SECONDS:
        _failed.pop(ip, None)
        return False
    return record[0] >= MAX_ATTEMPTS


def record_failure(ip):
    record = _failed.get(ip)
    if not record or time.time() - record[1] > LOCK_SECONDS:
        _failed[ip] = [1, time.time()]
    else:
        record[0] += 1


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("user"):
            if request.path.startswith("/api/"):
                return jsonify(error="Please sign in again."), 401
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapper


# ----------------------------------------------------------------------------
# AWS helpers
# ----------------------------------------------------------------------------
def aws_error(exc):
    """Turn a boto3 exception into a friendly JSON message."""
    app.logger.error("AWS error: %r", exc)
    code = ""
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")

    if isinstance(exc, NoCredentialsError):
        message = "AWS credentials were not found. Check your .env file or the EC2 IAM role."
    elif code == "NoSuchBucket":
        message = f"The S3 bucket '{Config.S3_BUCKET_NAME}' does not exist. Check S3_BUCKET_NAME."
    elif code in {"AccessDenied", "AllAccessDisabled", "403"}:
        message = "AWS refused the request. Check the IAM policy attached to your user or role."
    elif code in {"InvalidAccessKeyId", "SignatureDoesNotMatch", "ExpiredToken", "InvalidToken"}:
        message = "The AWS credentials are invalid or expired. Create new access keys and update .env."
    elif isinstance(exc, ClientError):
        message = "AWS returned an error. Please try again."
    else:
        message = "Could not connect to AWS. Check your internet connection and AWS_REGION."
    return jsonify(error=message), 502


def aws_guard(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except (BotoCoreError, ClientError) as exc:
            return aws_error(exc)

    return wrapper


def extension_of(name):
    return name.rsplit(".", 1)[1].lower() if "." in name else ""


def file_type_of(name):
    ext = extension_of(name)
    for label, extensions in FILE_TYPES.items():
        if ext in extensions:
            return label
    return "Other"


def list_files():
    """Return every file in the user's folder, newest first."""
    files = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=Config.S3_BUCKET_NAME, Prefix=KEY_PREFIX):
        for obj in page.get("Contents", []):
            name = obj["Key"][len(KEY_PREFIX):]
            if not name or "/" in name:
                continue
            files.append({
                "name": name,
                "size": obj["Size"],
                "type": file_type_of(name),
                "extension": extension_of(name),
                "viewable": extension_of(name) in VIEWABLE,
                "last_modified": obj["LastModified"].astimezone(timezone.utc).isoformat(),
            })
    files.sort(key=lambda f: f["last_modified"], reverse=True)
    return files


def object_exists(key):
    try:
        s3.head_object(Bucket=Config.S3_BUCKET_NAME, Key=key)
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code", "") in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise


def key_for(name):
    """Build the S3 key for a file name, or return None if the name is unsafe."""
    if not SAFE_NAME.match(name) or name.startswith("."):
        return None
    return KEY_PREFIX + name


def unique_name(name, existing):
    """Never overwrite: add a timestamp if the name is already used."""
    if name not in existing:
        return name
    stem, ext = os.path.splitext(name)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidate, counter = f"{stem}_{stamp}{ext}", 1
    while candidate in existing:
        candidate = f"{stem}_{stamp}-{counter}{ext}"
        counter += 1
    return candidate


def shorten(name, limit=150):
    if len(name) <= limit:
        return name
    stem, ext = os.path.splitext(name)
    return stem[: limit - len(ext)] + ext


def matches_signature(ext, head):
    """Check the first bytes of the file really look like its extension."""
    if ext == "pdf":
        return head.startswith(b"%PDF")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in {"jpg", "jpeg"}:
        return head.startswith(b"\xff\xd8\xff")
    if ext == "gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if ext == "webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext in {"zip", "docx", "xlsx", "pptx"}:
        return head.startswith(b"PK\x03\x04")
    return True  # text-like formats have no fixed signature


def stream_size(storage):
    storage.stream.seek(0, os.SEEK_END)
    size = storage.stream.tell()
    storage.stream.seek(0)
    return size


# ----------------------------------------------------------------------------
# Pages
# ----------------------------------------------------------------------------
@app.route("/")
def index():
    return redirect(url_for("dashboard" if session.get("user") else "login"))


@app.route("/health")
def health():
    return jsonify(status="ok")


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user"):
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        ip = request.remote_addr or "unknown"
        if is_locked(ip):
            flash("Too many failed attempts. Please wait 5 minutes and try again.", "danger")
            return render_template("login.html"), 429

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        # Both checks always run, so the response time does not reveal
        # whether the username was correct.
        user_ok = hmac.compare_digest(username.encode(), Config.ADMIN_USERNAME.encode())
        pass_ok = check_password_hash(Config.ADMIN_PASSWORD_HASH, password)

        if user_ok and pass_ok:
            _failed.pop(ip, None)
            session.clear()
            session["user"] = Config.ADMIN_USERNAME
            session.permanent = True
            app.logger.info("User '%s' signed in", username)
            return redirect(url_for("dashboard"))

        record_failure(ip)
        app.logger.warning("Failed sign-in attempt from %s", ip)
        flash("Incorrect username or password.", "danger")
        return render_template("login.html"), 401

    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    return render_template(
        "dashboard.html",
        username=session["user"],
        max_upload_mb=Config.MAX_UPLOAD_MB,
        max_files=Config.MAX_FILES_PER_UPLOAD,
        quota_mb=Config.STORAGE_QUOTA_MB,
        allowed_extensions=sorted(Config.ALLOWED_EXTENSIONS),
    )


# ----------------------------------------------------------------------------
# JSON API used by static/js/script.js
# ----------------------------------------------------------------------------
@app.get("/api/files")
@login_required
@aws_guard
def api_files():
    files = list_files()
    return jsonify(
        files=files,
        stats={
            "total_files": len(files),
            "total_bytes": sum(f["size"] for f in files),
            "quota_bytes": Config.STORAGE_QUOTA_MB * MB,
        },
    )


@app.post("/api/upload")
@login_required
@aws_guard
def api_upload():
    incoming = [f for f in request.files.getlist("files") if f and f.filename]
    if not incoming:
        return jsonify(error="Choose at least one file to upload."), 400
    if len(incoming) > Config.MAX_FILES_PER_UPLOAD:
        return jsonify(error=f"You can upload up to {Config.MAX_FILES_PER_UPLOAD} files at a time."), 400

    current = list_files()
    existing = {f["name"] for f in current}
    used = sum(f["size"] for f in current)

    uploaded, errors = [], []
    for item in incoming:
        original = item.filename
        name = shorten(secure_filename(original))
        ext = extension_of(name)

        problem = None
        if not name or not ext:
            problem = "The file name is not valid. Use letters, numbers, dots and dashes."
        elif ext not in Config.ALLOWED_EXTENSIONS:
            problem = f".{ext} files are not allowed."
        else:
            size = stream_size(item)
            head = item.stream.read(12)
            item.stream.seek(0)
            if size == 0:
                problem = "The file is empty."
            elif size > Config.MAX_UPLOAD_MB * MB:
                problem = f"The file is larger than {Config.MAX_UPLOAD_MB} MB."
            elif not matches_signature(ext, head):
                problem = f"The content does not look like a real .{ext} file."
            elif used + size > Config.STORAGE_QUOTA_MB * MB:
                problem = "Not enough storage left. Delete some files first."

        if problem:
            errors.append({"name": original, "error": problem})
            continue

        final_name = unique_name(name, existing)
        content_type = mimetypes.guess_type(final_name)[0] or "application/octet-stream"
        s3.upload_fileobj(
            item.stream,
            Config.S3_BUCKET_NAME,
            KEY_PREFIX + final_name,
            ExtraArgs={"ContentType": content_type, "ServerSideEncryption": "AES256"},
        )
        existing.add(final_name)
        used += size
        uploaded.append(final_name)
        app.logger.info("Uploaded %s (%d bytes)", final_name, size)

    status = 200 if uploaded else 400
    return jsonify(uploaded=uploaded, errors=errors), status


@app.get("/api/files/<filename>/url")
@login_required
@aws_guard
def api_file_url(filename):
    """Return a short-lived link. mode=download saves the file, mode=view opens it."""
    key = key_for(filename)
    if not key:
        return jsonify(error="Invalid file name."), 400
    if not object_exists(key):
        return jsonify(error="That file no longer exists."), 404

    mode = request.args.get("mode", "download")
    if mode == "view" and extension_of(filename) not in VIEWABLE:
        return jsonify(error="This file type cannot be previewed. Download it instead."), 400

    disposition = "inline" if mode == "view" else "attachment"
    url = s3.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": Config.S3_BUCKET_NAME,
            "Key": key,
            "ResponseContentDisposition": f'{disposition}; filename="{filename}"',
        },
        ExpiresIn=Config.PRESIGNED_URL_SECONDS,
    )
    return jsonify(url=url, expires_in=Config.PRESIGNED_URL_SECONDS)


@app.delete("/api/files/<filename>")
@login_required
@aws_guard
def api_delete(filename):
    key = key_for(filename)
    if not key:
        return jsonify(error="Invalid file name."), 400
    if not object_exists(key):
        return jsonify(error="That file no longer exists."), 404
    s3.delete_object(Bucket=Config.S3_BUCKET_NAME, Key=key)
    app.logger.info("Deleted %s", filename)
    return jsonify(deleted=filename)


# ----------------------------------------------------------------------------
# Error pages
# ----------------------------------------------------------------------------
@app.errorhandler(413)
def too_large(_):
    message = (
        f"Upload too large. The limit is {Config.MAX_UPLOAD_MB} MB per file "
        f"and {Config.MAX_FILES_PER_UPLOAD} files at a time."
    )
    if request.path.startswith("/api/"):
        return jsonify(error=message), 413
    return message, 413


@app.errorhandler(404)
def not_found(_):
    if request.path.startswith("/api/"):
        return jsonify(error="Not found."), 404
    return redirect(url_for("index"))


@app.errorhandler(500)
def server_error(exc):
    app.logger.exception("Unhandled error: %r", exc)
    if request.path.startswith("/api/"):
        return jsonify(error="Something went wrong on the server."), 500
    return "Something went wrong on the server.", 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=Config.DEBUG)
