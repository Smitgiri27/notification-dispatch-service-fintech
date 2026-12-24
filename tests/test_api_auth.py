"""Tests for authentication, JWT tokens, refresh, invalid auth, and error format."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_register_login_me_and_refresh_flow(client: TestClient) -> None:
    reg = client.post(
        "/auth/register",
        json={
            "email": "alice@example.com",
            "username": "alice",
            "password": "SecurePassword123!",
            "full_name": "Alice Doe",
            "role": "user",
        },
    )
    assert reg.status_code == 201
    body = reg.json()
    assert body["success"] is True
    assert body["data"]["email"] == "alice@example.com"
    assert "hashed_password" not in body["data"]
    assert "password" not in body["data"]

    login = client.post(
        "/auth/login",
        json={"email": "alice@example.com", "password": "SecurePassword123!"},
    )
    assert login.status_code == 200
    token_data = login.json()["data"]
    access_token = token_data["access_token"]
    refresh_token = token_data["refresh_token"]
    assert token_data["token_type"] == "bearer"

    me = client.get("/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me.status_code == 200
    assert me.json()["data"]["username"] == "alice"

    # Refresh token must not be accepted as access token
    wrong_type = client.get("/auth/me", headers={"Authorization": f"Bearer {refresh_token}"})
    assert wrong_type.status_code == 401
    assert wrong_type.json()["success"] is False
    assert wrong_type.json()["error"]["code"] == "INVALID_TOKEN_TYPE"

    # Refresh endpoint returns new valid tokens
    refreshed = client.post("/auth/refresh", json={"refresh_token": refresh_token})
    assert refreshed.status_code == 200
    new_access = refreshed.json()["data"]["access_token"]
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {new_access}"}).status_code == 200


def test_duplicate_registration_returns_consistent_error(client: TestClient) -> None:
    payload = {
        "email": "dup@example.com",
        "username": "dupuser",
        "password": "SecurePassword123!",
    }
    assert client.post("/auth/register", json=payload).status_code == 201
    dup = client.post("/auth/register", json=payload)
    assert dup.status_code == 409
    err = dup.json()
    assert err["success"] is False
    assert err["error"]["code"] == "EMAIL_ALREADY_EXISTS"
    assert "message" in err["error"]
    assert isinstance(err["error"]["details"], list)


def test_invalid_credentials_and_missing_jwt(client: TestClient) -> None:
    no_auth = client.get("/auth/me")
    assert no_auth.status_code == 401
    assert no_auth.json()["error"]["code"] == "MISSING_TOKEN"

    bad_jwt = client.get("/auth/me", headers={"Authorization": "Bearer not.a.real.jwt"})
    assert bad_jwt.status_code == 401
    assert bad_jwt.json()["error"]["code"] == "INVALID_TOKEN"

    bad_login = client.post(
        "/auth/login",
        json={"email": "nobody@example.com", "password": "wrong"},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_validation_error_uses_consistent_envelope(client: TestClient) -> None:
    res = client.post("/auth/register", json={"email": "not-an-email", "username": "a", "password": "123"})
    assert res.status_code == 422
    body = res.json()
    assert body["success"] is False
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert len(body["error"]["details"]) >= 1


def test_openapi_tags_and_auth_endpoints_present(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    tag_names = [t["name"] for t in spec.get("tags", [])]
    assert tag_names[0] == "Authentication"
    for path in ("/auth/register", "/auth/login", "/auth/refresh", "/auth/me"):
        assert path in spec["paths"]
        method = "get" if path == "/auth/me" else "post"
        assert spec["paths"][path][method]["tags"] == ["Authentication"]


def test_audit_logs_rejects_invalid_sort_order(
    client: TestClient,
    admin_auth: dict[str, object],
) -> None:
    headers = admin_auth["headers"]  # type: ignore[assignment]
    res = client.get("/audit-logs?sort_order=sideways", headers=headers)
    assert res.status_code == 422
    assert res.json()["success"] is False
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"
