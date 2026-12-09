"""Automated checks that run against a fake S3 (moto) - no AWS account needed.

Run:  pip install pytest moto
      python -m pytest -v
"""
import io
import os
import re
import sys

import boto3
import pytest
from moto import mock_aws
from werkzeug.security import generate_password_hash

BUCKET = "test-bucket"
os.environ.update({
    "SECRET_KEY": "test-secret-key-0123456789abcdef",
    "ADMIN_USERNAME": "admin",
    "ADMIN_PASSWORD_HASH": generate_password_hash("Passw0rd!123", method="pbkdf2:sha256"),
    "S3_BUCKET_NAME": BUCKET,
    "AWS_REGION": "ap-south-1",
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "MAX_UPLOAD_MB": "1",
})
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402

PDF = b"%PDF-1.4\n" + b"x" * 200


@pytest.fixture()
def client():
    with mock_aws():
        boto3.client("s3", region_name="ap-south-1").create_bucket(
            Bucket=BUCKET,
            CreateBucketConfiguration={"LocationConstraint": "ap-south-1"},
        )
        app_module._failed.clear()
        app_module.app.config["TESTING"] = True
        with app_module.app.test_client() as c:
            yield c


def token_from(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login(client, password="Passw0rd!123"):
    page = client.get("/login").get_data(as_text=True)
    return client.post("/login", data={
        "username": "admin", "password": password, "csrf_token": token_from(page),
    })


def api_token(client):
    html = client.get("/dashboard").get_data(as_text=True)
    return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)


def upload(client, name, data, content_type="application/octet-stream"):
    return client.post(
        "/api/upload",
        data={"files": (io.BytesIO(data), name, content_type)},
        headers={"X-CSRF-Token": api_token(client)},
        content_type="multipart/form-data",
    )


def test_dashboard_requires_login(client):
    assert client.get("/dashboard").status_code == 302
    assert client.get("/api/files").status_code == 401


def test_wrong_password_rejected(client):
    assert login(client, "wrong-password").status_code == 401


def test_login_success(client):
    assert login(client).status_code == 302
    assert client.get("/dashboard").status_code == 200


def test_lockout_after_five_failures(client):
    for _ in range(5):
        login(client, "nope")
    assert login(client).status_code == 429


def test_upload_list_download_delete(client):
    login(client)
    resp = upload(client, "report.pdf", PDF)
    assert resp.status_code == 200 and resp.get_json()["uploaded"] == ["report.pdf"]

    data = client.get("/api/files").get_json()
    assert data["stats"]["total_files"] == 1
    assert data["files"][0]["type"] == "PDF"

    url = client.get("/api/files/report.pdf/url?mode=download").get_json()["url"]
    assert "X-Amz-Signature" in url and "attachment" in url

    deleted = client.delete("/api/files/report.pdf", headers={"X-CSRF-Token": api_token(client)})
    assert deleted.status_code == 200
    assert client.get("/api/files").get_json()["stats"]["total_files"] == 0


def test_duplicate_names_are_not_overwritten(client):
    login(client)
    upload(client, "a.pdf", PDF)
    second = upload(client, "a.pdf", PDF).get_json()["uploaded"][0]
    assert second != "a.pdf"
    assert client.get("/api/files").get_json()["stats"]["total_files"] == 2


def test_blocked_extension(client):
    login(client)
    resp = upload(client, "virus.exe", b"MZ" + b"0" * 50)
    assert resp.status_code == 400 and "not allowed" in resp.get_json()["errors"][0]["error"]


def test_fake_extension_content_rejected(client):
    login(client)
    resp = upload(client, "fake.png", b"this is not a png at all")
    assert resp.status_code == 400


def test_file_too_large(client):
    login(client)
    resp = upload(client, "big.pdf", b"%PDF" + b"0" * (1024 * 1024 + 10))
    assert resp.status_code == 400 and "larger than" in resp.get_json()["errors"][0]["error"]


def test_empty_file_rejected(client):
    login(client)
    assert upload(client, "empty.txt", b"").status_code == 400


def test_csrf_required(client):
    login(client)
    resp = client.delete("/api/files/anything.pdf")
    assert resp.status_code == 400


def test_path_traversal_blocked(client):
    login(client)
    resp = client.delete("/api/files/..%2Fsecret.txt", headers={"X-CSRF-Token": api_token(client)})
    assert resp.status_code in (400, 404)


def test_missing_bucket_gives_friendly_error(client, monkeypatch):
    login(client)
    monkeypatch.setattr(app_module.Config, "S3_BUCKET_NAME", "bucket-that-does-not-exist")
    resp = client.get("/api/files")
    assert resp.status_code == 502 and "does not exist" in resp.get_json()["error"]
