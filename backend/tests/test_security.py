"""
Tests for Phase 3: Security hardening, file limits, account deletion, and safe errors.
"""

import os
import pytest
from firebase_admin import auth as firebase_auth
from fastapi.testclient import TestClient

import auth
from app import app


def test_invalid_file_type_rejected():
    """Uploading executable or unsupported file type must return 400 Bad Request."""
    client = TestClient(app)
    bad_file = ("script.py", b"print('malicious')", "text/x-python")
    resp = client.post(
        "/api/upload",
        files={"file": bad_file},
        headers={"Authorization": "Bearer sec_user"},
    )
    assert resp.status_code == 400
    assert "Invalid file format" in str(resp.json()["detail"])


def test_file_size_limit_rejection(monkeypatch):
    """Uploading file larger than MAX_UPLOAD_SIZE_MB must be rejected with 413."""
    monkeypatch.setenv("MAX_UPLOAD_SIZE_MB", "1")  # 1MB limit for test
    client = TestClient(app)

    # 1.5 MB payload
    large_csv = b"col1,col2\n" + (b"123,456\n" * 160000)
    resp = client.post(
        "/api/upload",
        files={"file": ("large.csv", large_csv, "text/csv")},
        headers={"Authorization": "Bearer sec_user"},
    )
    assert resp.status_code == 413
    assert "File Too Large" in str(resp.json()["detail"])


def test_account_and_data_deletion(client, tmp_storage):
    """Calling DELETE /api/account permanently removes user files and directory."""
    store, _ = tmp_storage
    uid = "user_to_delete_999"

    # Pre-create sample file in user storage
    user_ds_dir = os.path.join(store.base_dir, uid, "datasets")
    os.makedirs(user_ds_dir, exist_ok=True)
    sample_file = os.path.join(user_ds_dir, "my_data.csv")
    with open(sample_file, "w") as f:
        f.write("a,b\n1,2\n")

    assert os.path.exists(sample_file)

    # Request deletion
    resp = client.delete(
        "/api/account",
        headers={"Authorization": f"Bearer {uid}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["deleted"] is True

    # Verify user directory was destroyed
    assert not os.path.exists(os.path.join(store.base_dir, uid))


def test_account_deletion_cannot_escape_storage_root(client, tmp_storage):
    _, storage_tmp = tmp_storage
    outside_user_root = storage_tmp / "victim"
    sentinel = outside_user_root / "keep.txt"
    outside_user_root.mkdir()
    sentinel.write_text("preserve", encoding="utf-8")

    response = client.delete(
        "/api/account",
        headers={"Authorization": "Bearer ../victim"},
    )

    assert response.status_code == 200
    assert sentinel.read_text(encoding="utf-8") == "preserve"


def test_secure_error_messages_no_stack_trace():
    """Unhandled internal errors must not leak Python stack traces to clients."""
    client = TestClient(app)
    # Target nonexistent endpoint or trigger 404/405/500
    resp = client.get("/api/nonexistent-route-999")
    assert resp.status_code == 404
    # Response should not contain File, line, Traceback
    assert "Traceback" not in resp.text
    assert "site-packages" not in resp.text


def test_invalid_firebase_token_returns_401(client, monkeypatch):
    monkeypatch.setattr(auth, "DEV_AUTH", False)
    monkeypatch.setattr(auth, "_firebase_app", lambda: object())

    def reject_token(token, app, check_revoked=False):
        assert check_revoked is True
        raise firebase_auth.InvalidIdTokenError("invalid token")

    monkeypatch.setattr(firebase_auth, "verify_id_token", reject_token)
    response = client.get(
        "/api/code/history",
        headers={"Authorization": "Bearer invalid-token"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired authentication token."


def test_revoked_firebase_token_returns_401(client, monkeypatch):
    monkeypatch.setattr(auth, "DEV_AUTH", False)
    monkeypatch.setattr(auth, "_firebase_app", lambda: object())

    def reject_revoked_token(token, app, check_revoked=False):
        assert check_revoked is True
        raise firebase_auth.RevokedIdTokenError("revoked token")

    monkeypatch.setattr(firebase_auth, "verify_id_token", reject_revoked_token)
    response = client.get(
        "/api/code/history",
        headers={"Authorization": "Bearer revoked-token"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired authentication token."


def test_firebase_setup_failure_returns_503(client, monkeypatch):
    monkeypatch.setattr(auth, "DEV_AUTH", False)

    def fail_initialization():
        raise RuntimeError("credentials unavailable")

    monkeypatch.setattr(auth, "_firebase_app", fail_initialization)
    response = client.get(
        "/api/code/history",
        headers={"Authorization": "Bearer firebase-id-token"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Authentication service is not configured correctly."


def test_development_auth_is_ignored_outside_development_or_test(monkeypatch):
    monkeypatch.setenv("DEV_AUTH", "1")
    monkeypatch.setenv("APP_ENV", "production")

    assert auth._development_auth_enabled() is False


def test_development_auth_rejects_non_loopback_clients(client, monkeypatch):
    monkeypatch.setattr(auth, "DEV_AUTH", True)
    monkeypatch.setattr(auth, "APP_ENV", "development")

    response = client.get(
        "/api/code/history",
        headers={"Authorization": "Bearer local-user"},
    )

    assert response.status_code == 403
    assert "loopback" in response.json()["detail"]
