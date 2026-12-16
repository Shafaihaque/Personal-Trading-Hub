from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
import bcrypt
from datetime import timedelta
import os
from pydantic import BaseModel, EmailStr, Field, field_validator
from app.deps import get_db
from app.models1.models import User
from .jwt_handler import create_access_token, create_refresh_token

router = APIRouter()
ACCESS_EXPIRE_MIN = int(os.getenv("ACCESS_TOKEN_EXPIRE_MIN", 60))

# bcrypt only looks at the first 72 bytes of a password, and bcrypt>=5
# raises ValueError for anything longer, so longer passwords are rejected.
MAX_PASSWORD_BYTES = 72


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def verify_password(password: str, hashed: str | None) -> bool:
    """False for accounts with no password (Google sign-in) or bad input,
    instead of raising. Hashes made earlier by passlib use the same $2b$
    format and verify fine."""
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("ascii"))
    except ValueError:
        return False


class AuthBody(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1)

    @field_validator("password")
    @classmethod
    def _password_fits_bcrypt(cls, v: str) -> str:
        if len(v.encode("utf-8")) > MAX_PASSWORD_BYTES:
            raise ValueError(f"password must be at most {MAX_PASSWORD_BYTES} bytes")
        return v

@router.post("/register")
def register(body: AuthBody, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == body.email).first():
        raise HTTPException(status_code=409, detail="email exists")
    hashed = hash_password(body.password)
    user = User(email=body.email, hashed_password=hashed)
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"id": user.id, "email": user.email}

@router.post("/login")
def login(body: AuthBody, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == body.email).first()
    if not user or not verify_password(body.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="bad creds")
    access = create_access_token(
        data={"sub": user.email, "id": user.id},
        expires_delta=timedelta(minutes=ACCESS_EXPIRE_MIN),
    )
    refresh = create_refresh_token(data={"sub": user.email, "id": user.id})
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer"}