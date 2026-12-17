from datetime import timedelta

import jwt
import pytest
from sqlalchemy import select

from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.models.auth import User


def test_complete_backend_authentication_and_jwt_lifecycle(client, db_session):
    # 1. Password hash verification unit guarantees (bcrypt $2b$12$, invalid hash fallback)
    hashed = hash_password("SecurePass@2026")
    assert hashed.startswith("$2b$12$")
    assert len(hashed) == 60
    assert verify_password("SecurePass@2026", hashed) is True
    assert verify_password("WrongPass@2026", hashed) is False
    assert verify_password("SecurePass@2026", "not-a-valid-bcrypt-hash") is False

    # 2. JWT creation, validation, tampered and expired token handling
    tok = create_access_token("1", extra_claims={"username": "HNA_TRACKER"})
    decoded = decode_access_token(tok)
    assert decoded["sub"] == "1"
    assert decoded["username"] == "HNA_TRACKER"

    with pytest.raises(jwt.PyJWTError):
        decode_access_token(tok + "tamper")

    expired_tok = create_access_token("1", expires_delta=timedelta(seconds=-5))
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_access_token(expired_tok)

    # 3. Unknown username & incorrect password yield uniform 401
    unknown = client.post("/api/v1/auth/login", json={"username": "nonexistent_user", "password": "HNA_1234"})
    wrong_pw = client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "WrongPassword!"})
    assert unknown.status_code == 401
    assert wrong_pw.status_code == 401
    assert unknown.json()["detail"] == wrong_pw.json()["detail"] == "Invalid username or password"

    # 4. Invalid login payloads rejected with 422
    assert client.post("/api/v1/auth/login", json={}).status_code == 422
    assert client.post("/api/v1/auth/login", json={"username": "A", "password": "x"}).status_code == 422
    assert client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": ""}).status_code == 422

    # 5. Valid login with exact, lowercase, and whitespace-padded username succeeds
    for entered_user in ("HNA_TRACKER", "hna_tracker", "  hna_tracker  "):
        ok = client.post("/api/v1/auth/login", json={"username": entered_user, "password": "HNA_1234"})
        assert ok.status_code == 200, ok.text
        body = ok.json()
        assert body["user"]["username"] == "HNA_TRACKER"
        assert "access_token" in body

    token = ok.json()["access_token"]
    hdrs = {"Authorization": f"Bearer {token}"}

    # 6. Authenticated API requests succeed with valid JWT, fail with 401 without/invalid JWT
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer bad.jwt.token"}).status_code == 401
    me_resp = client.get("/api/v1/auth/me", headers=hdrs)
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == "HNA_TRACKER"
    assert client.get("/api/v1/events", headers=hdrs).status_code == 200

    # 7. Inactive user blocks both /auth/login and existing JWTs cleanly
    user = db_session.execute(select(User).where(User.username == "HNA_TRACKER")).scalar_one()
    user.is_active = False
    db_session.commit()

    assert client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "HNA_1234"}).status_code == 401
    assert client.get("/api/v1/auth/me", headers=hdrs).status_code == 401

    # Reactivate, logout, and verify subsequent login works cleanly
    user.is_active = True
    db_session.commit()
    assert client.post("/api/v1/auth/logout", headers=hdrs).status_code == 200
    relogin = client.post("/api/v1/auth/login", json={"username": "HNA_TRACKER", "password": "HNA_1234"})
    assert relogin.status_code == 200
