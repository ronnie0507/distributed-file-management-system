from dataclasses import dataclass
import json
import os
import threading

import firebase_admin
from firebase_admin import auth as firebase_auth
from firebase_admin import credentials
from google.auth.exceptions import DefaultCredentialsError, TransportError
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import id_token as google_id_token


class FirebaseNotConfiguredError(RuntimeError):
    """Raised when Firebase project configuration is missing."""


class FirebaseTokenInvalidError(ValueError):
    """Raised when a Firebase ID token fails verification."""


class FirebaseVerificationUnavailableError(RuntimeError):
    """Raised when Firebase's public signing keys cannot be reached."""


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
_FIREBASE_ID_TOKEN_CERTS_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/"
    "securetoken@system.gserviceaccount.com"
)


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
            try:
                cred = credentials.Certificate(json.loads(service_account_json))
            except (json.JSONDecodeError, ValueError) as exc:
                raise FirebaseNotConfiguredError(
                    "FIREBASE_SERVICE_ACCOUNT_JSON must contain a valid service-account JSON key."
                ) from exc
            _HAS_SERVICE_CREDENTIALS = True
            options = {"projectId": project_id} if project_id else None
            return firebase_admin.initialize_app(cred, options=options)

        if credentials_path:
            try:
                cred = credentials.Certificate(credentials_path)
            except (OSError, ValueError) as exc:
                raise FirebaseNotConfiguredError(
                    "GOOGLE_APPLICATION_CREDENTIALS must point to a readable service-account JSON key."
                ) from exc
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
    """Verify a Firebase ID token using configured project claims and signing keys."""
    if not id_token or not id_token.strip():
        raise FirebaseTokenInvalidError("Firebase ID token is required.")

    app = _ensure_firebase_app()
    if _HAS_SERVICE_CREDENTIALS:
        try:
            decoded = firebase_auth.verify_id_token(
                id_token.strip(),
                app=app,
                check_revoked=True,
            )
        except DefaultCredentialsError as exc:
            raise FirebaseNotConfiguredError(
                "Firebase Admin credentials are unavailable. Check the configured "
                "service-account credentials."
            ) from exc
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
    else:
        try:
            project_id = app.project_id
        except DefaultCredentialsError as exc:
            raise FirebaseNotConfiguredError(
                "FIREBASE_PROJECT_ID is required for Firebase token verification."
            ) from exc
        if not project_id:
            raise FirebaseNotConfiguredError(
                "FIREBASE_PROJECT_ID is required for Firebase token verification."
            )

        try:
            decoded = google_id_token.verify_token(
                id_token.strip(),
                request=GoogleAuthRequest(),
                audience=project_id,
                certs_url=_FIREBASE_ID_TOKEN_CERTS_URL,
            )
        except TransportError as exc:
            raise FirebaseVerificationUnavailableError(
                "Firebase token verification is temporarily unavailable."
            ) from exc
        except ValueError as exc:
            raise FirebaseTokenInvalidError(
                "Firebase authentication token is invalid or expired."
            ) from exc

        uid = decoded.get("sub")
        if (
            decoded.get("iss") != f"https://securetoken.google.com/{project_id}"
            or not isinstance(uid, str)
            or not uid
            or len(uid) > 128
        ):
            raise FirebaseTokenInvalidError(
                "Firebase authentication token has invalid identity claims."
            )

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
