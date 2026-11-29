from dataclasses import dataclass
import json
import os
import threading

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials


class FirebaseNotConfiguredError(RuntimeError):
    """Raised when Firebase project configuration is missing."""


class FirebaseTokenInvalidError(ValueError):
    """Raised when a Firebase ID token fails verification."""


@dataclass(frozen=True)
class FirebaseIdentity:
    uid: str
    email: str
    email_verified: bool


def is_configured_admin_email(email: str) -> bool:
    """Return True if the normalized email is in server-side DFMS_ADMIN_EMAILS."""
    normalized = email.strip().lower()
    if not normalized:
        return False
    raw = os.getenv("DFMS_ADMIN_EMAILS", "")
    allowed = {
        entry.strip().lower()
        for entry in raw.split(",")
        if entry.strip()
    }
    return normalized in allowed


_INIT_LOCK = threading.Lock()
_HAS_SERVICE_CREDENTIALS = False


def _ensure_firebase_app() -> firebase_admin.App:
    global _HAS_SERVICE_CREDENTIALS
    try:
        return firebase_admin.get_app()
    except ValueError:
        pass

    with _INIT_LOCK:
        try:
            return firebase_admin.get_app()
        except ValueError:
            pass

        project_id = (
            os.getenv("FIREBASE_PROJECT_ID")
            or os.getenv("VITE_FIREBASE_PROJECT_ID")
            or ""
        ).strip()
        service_account_json = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
        credentials_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()

        if service_account_json:
            cred = credentials.Certificate(json.loads(service_account_json))
            _HAS_SERVICE_CREDENTIALS = True
            options = {"projectId": project_id} if project_id else None
            return firebase_admin.initialize_app(cred, options=options)

        if credentials_path:
            cred = credentials.Certificate(credentials_path)
            _HAS_SERVICE_CREDENTIALS = True
            options = {"projectId": project_id} if project_id else None
            return firebase_admin.initialize_app(cred, options=options)

        if not project_id:
            raise FirebaseNotConfiguredError(
                "FIREBASE_PROJECT_ID is required for Firebase token verification."
            )

        _HAS_SERVICE_CREDENTIALS = False
        return firebase_admin.initialize_app(options={"projectId": project_id})


def verify_firebase_id_token(id_token: str) -> FirebaseIdentity:
    """Verify a Firebase ID token using the Firebase Admin SDK."""
    if not id_token or not id_token.strip():
        raise FirebaseTokenInvalidError("Firebase ID token is required.")

    app = _ensure_firebase_app()
    try:
        decoded = firebase_auth.verify_id_token(
            id_token.strip(),
            app=app,
            check_revoked=_HAS_SERVICE_CREDENTIALS,
        )
    except (
        firebase_auth.InvalidIdTokenError,
        firebase_auth.ExpiredIdTokenError,
        firebase_auth.RevokedIdTokenError,
        firebase_auth.CertificateFetchError,
        ValueError,
    ) as exc:
        raise FirebaseTokenInvalidError(
            "Firebase authentication token is invalid or expired."
        ) from exc

    email = str(decoded.get("email") or "").strip().lower()
    uid = str(decoded.get("uid") or decoded.get("sub") or "").strip()
    if not email or not uid:
        raise FirebaseTokenInvalidError(
            "Firebase authentication token is missing required identity claims."
        )

    return FirebaseIdentity(
        uid=uid,
        email=email,
        email_verified=bool(decoded.get("email_verified", False)),
    )
