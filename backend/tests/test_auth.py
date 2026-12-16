"""
Tests for token handling and email/password auth.

Uses an in-memory SQLite database in place of Postgres; only the users
table is needed.
"""

import os

os.environ.setdefault("SECRET_KEY", "test-secret")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.deps import get_db
from app.models1.models import User
from app.routers import local_logging_in
from app.routers.AuthenticationRoutes import router as auth_router
from app.routers.jwt_handler import create_access_token, create_refresh_token


@pytest.fixture
def client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    User.__table__.create(engine)
    Session = sessionmaker(bind=engine)

    def override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app = FastAPI()
    app.include_router(auth_router, prefix="/api")
    app.include_router(local_logging_in.router, prefix="/api/auth")
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        c.session_factory = Session
        yield c


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Access vs refresh tokens
# ---------------------------------------------------------------------------

class TestTokenTypes:

    def test_access_token_is_accepted(self, client):
        token = create_access_token({"sub": "a@example.com", "id": 1})
        res = client.get("/api/me", headers=_bearer(token))
        assert res.status_code == 200
        assert res.json() == {"id": 1, "email": "a@example.com"}

    def test_refresh_token_is_rejected_as_access_token(self, client):
        token = create_refresh_token({"sub": "a@example.com", "id": 1})
        res = client.get("/api/me", headers=_bearer(token))
        assert res.status_code == 401

    def test_legacy_access_token_without_type_is_accepted(self, client):
        # Access tokens issued before the "type" claim was added
        from jose import jwt
        from app.routers.jwt_handler import SECRET_KEY, ALGORITHM, _exp_in
        from datetime import timedelta
        token = jwt.encode(
            {"sub": "a@example.com", "id": 1, "exp": _exp_in(timedelta(minutes=5))},
            SECRET_KEY, algorithm=ALGORITHM,
        )
        assert client.get("/api/me", headers=_bearer(token)).status_code == 200

    def test_refresh_endpoint_issues_access_token(self, client):
        rt = create_refresh_token({"sub": "a@example.com", "id": 1})
        res = client.post("/api/refresh", json={"refresh_token": rt})
        assert res.status_code == 200
        new_access = res.json()["access_token"]
        assert client.get("/api/me", headers=_bearer(new_access)).status_code == 200

    def test_refresh_endpoint_rejects_access_token(self, client):
        at = create_access_token({"sub": "a@example.com", "id": 1})
        res = client.post("/api/refresh", json={"refresh_token": at})
        assert res.status_code == 401


# ---------------------------------------------------------------------------
# Google OAuth callback (Google's token exchange is faked)
# ---------------------------------------------------------------------------

class TestGoogleCallback:

    def _fake_google(self, monkeypatch, token):
        from app.routers import AuthenticationRoutes

        async def fake_authorize_access_token(request):
            if isinstance(token, Exception):
                raise token
            return token

        monkeypatch.setattr(
            AuthenticationRoutes.oauth.google, "authorize_access_token", fake_authorize_access_token
        )
        monkeypatch.setenv("FRONTEND_REDIRECT_URI", "http://frontend.test/auth/callback")

    def test_callback_creates_user_and_redirects_with_tokens(self, client, monkeypatch, capsys):
        from urllib.parse import urlparse, parse_qs
        self._fake_google(monkeypatch, {
            "access_token": "google-access-token-SHOULD-NOT-BE-LOGGED",
            "userinfo": {"email": "oauth@example.com", "name": "O Auth"},
        })

        res = client.get("/api/auth/google/callback", follow_redirects=False)
        assert res.status_code == 302
        loc = urlparse(res.headers["location"])
        assert f"{loc.scheme}://{loc.netloc}{loc.path}" == "http://frontend.test/auth/callback"
        q = parse_qs(loc.query)

        # The access token from the redirect works; the refresh token does not
        assert client.get("/api/me", headers=_bearer(q["access_token"][0])).json()["email"] == "oauth@example.com"
        assert client.get("/api/me", headers=_bearer(q["refresh_token"][0])).status_code == 401

        db = client.session_factory()
        user = db.query(User).filter(User.email == "oauth@example.com").one()
        assert user.hashed_password is None
        db.close()

        # Nothing about the Google token or our JWTs is printed
        out = capsys.readouterr()
        assert "SHOULD-NOT-BE-LOGGED" not in out.out + out.err
        assert q["access_token"][0] not in out.out + out.err

    def test_callback_reuses_existing_user(self, client, monkeypatch):
        db = client.session_factory()
        db.add(User(email="existing@example.com", hashed_password=None))
        db.commit()
        db.close()
        self._fake_google(monkeypatch, {"access_token": "x", "userinfo": {"email": "existing@example.com"}})

        assert client.get("/api/auth/google/callback", follow_redirects=False).status_code == 302
        db = client.session_factory()
        assert db.query(User).filter(User.email == "existing@example.com").count() == 1
        db.close()

    def test_callback_state_mismatch_redirects_to_login(self, client, monkeypatch):
        from authlib.integrations.base_client.errors import MismatchingStateError
        self._fake_google(monkeypatch, MismatchingStateError())
        res = client.get("/api/auth/google/callback", follow_redirects=False)
        assert res.status_code == 302
        assert "error=state" in res.headers["location"]
