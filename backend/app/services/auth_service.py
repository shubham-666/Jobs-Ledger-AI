from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from sqlalchemy.orm import Session

from app.models.v2_entities import UserAccount, UserSession
from app.services.security_defence import record_audit_log

JWT_SECRET = os.environ.get("CAREERPILOT_JWT_SECRET", "dev-ephemeral-secret-change-in-prod")
JWT_ALG = "HS256"


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}:{dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = stored.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def register_user(db: Session, email: str, password: str, role: str = "candidate") -> dict[str, Any]:
    existing = db.query(UserAccount).filter(UserAccount.email == email.lower().strip()).first()
    if existing:
        raise ValueError("Email already registered")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")

    token = secrets.token_urlsafe(24)
    user = UserAccount(
        email=email.lower().strip(),
        password_hash=hash_password(password),
        role=role,
        email_verified=False,
        verification_token=token,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    record_audit_log(db, user.id, "auth:register", "user_account", user.id)
    return {"user_id": user.id, "email": user.email, "verification_token": token}


def verify_email(db: Session, token: str) -> UserAccount:
    user = db.query(UserAccount).filter(UserAccount.verification_token == token).first()
    if not user:
        raise ValueError("Invalid verification token")
    user.email_verified = True
    user.verification_token = None
    db.commit()
    db.refresh(user)
    record_audit_log(db, user.id, "auth:verify_email", "user_account", user.id)
    return user


def login_user(db: Session, email: str, password: str) -> dict[str, Any]:
    user = db.query(UserAccount).filter(UserAccount.email == email.lower().strip(), UserAccount.is_active.is_(True)).first()
    if not user or not verify_password(password, user.password_hash):
        raise PermissionError("Invalid credentials")

    jti = str(uuid.uuid4())
    exp = datetime.now(timezone.utc) + timedelta(hours=12)
    sess = UserSession(user_id=user.id, jti=jti, expires_at=exp)
    db.add(sess)
    db.commit()

    token = jwt.encode(
        {"sub": user.id, "email": user.email, "role": user.role, "jti": jti, "exp": exp},
        JWT_SECRET,
        algorithm=JWT_ALG,
    )
    record_audit_log(db, user.id, "auth:login", "user_session", sess.id)
    return {"access_token": token, "token_type": "bearer", "user_id": user.id, "role": user.role}


def authenticate_token(db: Session, token: str) -> UserAccount:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except jwt.PyJWTError as exc:
        raise PermissionError(f"Invalid or expired token: {exc}")

    sess = db.query(UserSession).filter(UserSession.jti == payload["jti"], UserSession.revoked.is_(False)).first()
    if not sess:
        raise PermissionError("Session has been revoked")

    user = db.query(UserAccount).filter(UserAccount.id == payload["sub"], UserAccount.is_active.is_(True)).first()
    if not user:
        raise PermissionError("User account inactive or missing")
    return user


def logout_all_devices(db: Session, user_id: str) -> int:
    count = db.query(UserSession).filter(UserSession.user_id == user_id, UserSession.revoked.is_(False)).update({"revoked": True})
    db.commit()
    record_audit_log(db, user_id, "auth:logout_all", "user_account", user_id, {"revoked_sessions": count})
    return count
