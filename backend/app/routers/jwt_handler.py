import os
from datetime import datetime, timedelta, timezone
from typing import Dict, Any
from jose import jwt, JWTError

# In production (Railway) these come from env vars set in the dashboard.
# In local dev they come from the .env file loaded in main.py.
SECRET_KEY = os.getenv("SECRET_KEY") or os.getenv("JWT_SECRET") or os.getenv("SESSION_SECRET")
if not SECRET_KEY:
    raise RuntimeError(
        "SECRET_KEY / JWT_SECRET / SESSION_SECRET env var is not set. "
        "Add it to Railway environment variables."
    )
ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")

def _exp_in(delta: timedelta) -> int:
    """UTC unix timestamp now + delta."""
    return int((datetime.now(timezone.utc) + delta).timestamp())

def create_access_token(data: Dict[str, Any], expires_delta: timedelta = timedelta(minutes=45)) -> str:
    to_encode = {**data, "exp": _exp_in(expires_delta), "type": "access"}
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def create_refresh_token(data: Dict[str, Any], expires_delta: timedelta = timedelta(days=30)) -> str:
    to_encode = {**data, "exp": _exp_in(expires_delta), "type": "refresh"}
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def decode_access_token(token: str) -> Dict[str, Any]:
    """Decode an access token. Refresh tokens are rejected: they live for 30
    days and must only be accepted by the /refresh endpoint. Tokens issued
    before the "type" claim existed have no type and are still accepted."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError as e:
        raise JWTError("Token is invalid/expired.") from e
    if payload.get("type", "access") != "access":
        raise JWTError("Not an access token.")
    return payload

def decode_refresh_token(token: str) -> Dict[str, Any]:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("type") != "refresh":
            raise JWTError("Bad type.")
        return payload
    except JWTError as e:
        raise JWTError("Refresh token is invalid or expired.") from e
