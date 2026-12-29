import http.client
import json
import os
from urllib.parse import urlencode
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

if __package__ == "backend.api.routes":
    from ...database.session import get_db
    from ...database.models import User
    from ...engines.audit import record_audit_event
    from ...engines.access import access_engine
    from ...engines.firebase_auth import (
        FirebaseNotConfiguredError,
        FirebaseTokenInvalidError,
        FirebaseVerificationUnavailableError,
        is_configured_admin_email,
        verify_firebase_id_token,
    )
    from ...observability import request_context_values
    from ..dependencies import get_current_user
else:
    from database.session import get_db
    from database.models import User
    from engines.audit import record_audit_event
    from engines.access import access_engine
    from engines.firebase_auth import (
        FirebaseNotConfiguredError,
        FirebaseTokenInvalidError,
        FirebaseVerificationUnavailableError,
        is_configured_admin_email,
        verify_firebase_id_token,
    )
    from observability import request_context_values
    from api.dependencies import get_current_user


router = APIRouter(prefix="/api/auth", tags=["authentication"])
_REFRESH_COOKIE_NAME = "dfms_refresh"
_REFRESH_COOKIE_PATH = "/api/auth"
_REFRESH_COOKIE_MAX_AGE = 30 * 24 * 60 * 60


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=100)
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class FirebaseLoginRequest(BaseModel):
    id_token: str = Field(min_length=1, max_length=8192)


class FirebaseRegisterRequest(BaseModel):
    id_token: str = Field(min_length=1, max_length=8192)
    username: str | None = Field(default=None, min_length=3, max_length=100)


class UserResponse(BaseModel):
    user_id: str
    username: str
    email: str
    role: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = 900


class FirebaseAuthResponse(TokenResponse):
    user: UserResponse


_VALID_DFMS_ROLES = frozenset({"admin", "manager", "editor", "viewer"})
def _refresh_cookie_secure() -> bool:
    default = "true" if os.getenv("APP_ENV", "development").lower() == "production" else "false"
    return os.getenv("REFRESH_COOKIE_SECURE", default).lower() == "true"


def _set_refresh_cookie(response: Response, token: str, request: Request) -> None:
    persistent = getattr(request.state, "remember", request.cookies.get("dfms_session_only") != "1")
    if persistent:
        response.delete_cookie("dfms_session_only", path=_REFRESH_COOKIE_PATH)
    else:
        response.set_cookie("dfms_session_only", "1", path=_REFRESH_COOKIE_PATH,
                            httponly=True, secure=_refresh_cookie_secure(), samesite="strict")
    response.set_cookie(
        key=_REFRESH_COOKIE_NAME,
        value=token,
        max_age=_REFRESH_COOKIE_MAX_AGE if persistent else None,
        httponly=True,
        secure=_refresh_cookie_secure(),
        samesite="strict",
        path=_REFRESH_COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=_REFRESH_COOKIE_NAME,
        httponly=True,
        secure=_refresh_cookie_secure(),
        samesite="strict",
        path=_REFRESH_COOKIE_PATH,
    )


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=UserResponse,
)
def register(
    http_request: Request,
    payload: RegisterRequest,
    db: Session = Depends(get_db),
) -> UserResponse:
    if is_configured_admin_email(str(payload.email)):
        raise HTTPException(409, detail={"code": "ACCOUNT_ALREADY_EXISTS", "message": "This address is reserved."})
    try:
        user = access_engine.register_user(
            db,
            username=payload.username,
            email=str(payload.email),
            password=payload.password,
        )
        request_id, client_ip = request_context_values(http_request)
        record_audit_event(
            db,
            action="registration_succeeded",
            resource_type="user",
            actor_user_id=user.user_id,
            resource_id=user.user_id,
            ip_address=client_ip,
            request_id=request_id,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        request_id, client_ip = request_context_values(http_request)
        record_audit_event(
            db,
            action="registration_failed",
            resource_type="authentication",
            ip_address=client_ip,
            request_id=request_id,
            details={"reason": "account_conflict"},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ACCOUNT_ALREADY_EXISTS",
                "message": "The username or email is already registered.",
            },
        ) from exc
    return UserResponse(
        user_id=str(user.user_id),
        username=user.username,
        email=user.email,
        role=user.role,
    )


@router.post("/login", response_model=TokenResponse)
def login(
    http_request: Request,
    response: Response,
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    user = access_engine.authenticate_user(
        db,
        email=str(payload.email),
        password=payload.password,
    )
    request_id, client_ip = request_context_values(http_request)
    if user is None:
        record_audit_event(
            db,
            action="login_failed",
            resource_type="authentication",
            ip_address=client_ip,
            request_id=request_id,
            details={"reason": "invalid_credentials"},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
            detail={
                "code": "INVALID_CREDENTIALS",
                "message": "Email or password is incorrect.",
            },
        )
    session, refresh_token = access_engine.create_refresh_session(
        db,
        user_id=user.user_id,
    )
    token = access_engine.create_access_token(
        user.user_id,
        session_id=session.session_id,
    )
    record_audit_event(
        db,
        action="login_succeeded",
        resource_type="authentication_session",
        actor_user_id=user.user_id,
        resource_id=session.session_id,
        ip_address=client_ip,
        request_id=request_id,
    )
    db.commit()
    _set_refresh_cookie(response, refresh_token, http_request)
    return TokenResponse(access_token=token)


@router.post("/firebase", response_model=FirebaseAuthResponse)
def firebase_login(
    http_request: Request,
    response: Response,
    payload: FirebaseLoginRequest,
    db: Session = Depends(get_db),
) -> FirebaseAuthResponse:
    request_id, client_ip = request_context_values(http_request)
    try:
        identity = verify_firebase_id_token(payload.id_token)
    except FirebaseNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "FIREBASE_NOT_CONFIGURED",
                "message": str(exc),
            },
        ) from exc
    except FirebaseVerificationUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "FIREBASE_VERIFICATION_UNAVAILABLE",
                "message": str(exc),
            },
        ) from exc
    except FirebaseTokenInvalidError as exc:
        record_audit_event(
            db,
            action="firebase_login_failed",
            resource_type="authentication",
            ip_address=client_ip,
            request_id=request_id,
            details={"reason": "invalid_firebase_token"},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
            detail={
                "code": "INVALID_FIREBASE_TOKEN",
                "message": "Firebase authentication token is invalid or expired.",
            },
        ) from exc

    is_admin_email = is_configured_admin_email(identity.email)
    user = db.scalar(select(User).where(User.email == identity.email).with_for_update())
    if user is not None and user.firebase_uid not in (None, identity.uid):
        raise HTTPException(403, detail={"code": "IDENTITY_MISMATCH", "message": "This identity is not linked to the account."})
    # A development-only bootstrap for a pre-existing Firebase account.
    # Never claim an unlinked legacy profile or replace an existing UID.
    local_admin = (
        os.getenv("APP_ENV") == "development"
        and is_admin_email
        and identity.email == os.getenv("DFMS_LOCAL_ADMIN_EMAIL", "").strip().lower()
        and (user is None or user.firebase_uid == identity.uid)
    )
    if (is_admin_email or (user is not None and (user.firebase_uid is None or user.role == "admin"))) and not (identity.email_verified or local_admin):
        raise HTTPException(403, detail={"code": "VERIFY_EMAIL", "message": "Verify your email address before signing in."})
    recovery = getattr(http_request.state, "recovery_read_only", False)
    if recovery and (user is None or user.firebase_uid is None):
        raise HTTPException(
            503,
            detail={
                "code": "RECOVERY_READ_ONLY",
                "message": "New account links are paused during recovery.",
            },
            headers={"Retry-After": "60"},
        )
    if user is None and is_admin_email:
        base_name = re.sub(r"[^a-zA-Z0-9._-]", "_", identity.email.split("@")[0])[:80] or "admin"
        candidate = base_name
        suffix = 1
        while db.scalar(select(User).where(User.username == candidate)) is not None:
            candidate = f"{base_name}_{suffix}"
            suffix += 1
        user = User(
            username=candidate,
            email=identity.email,
            password_hash=access_engine.hash_password(secrets.token_urlsafe(32)),
            role="admin",
        )
        db.add(user)
        db.flush()
    elif not recovery and user is not None and user.suspended_at is None and is_admin_email and user.role != "admin":
        user.role = "admin"
        db.flush()

    if user is None or user.suspended_at is not None or user.role not in _VALID_DFMS_ROLES:
        record_audit_event(
            db,
            action="firebase_login_denied",
            resource_type="authentication",
            actor_user_id=user.user_id if user is not None else None,
            ip_address=client_ip,
            request_id=request_id,
            details={"reason": "account_not_authorized"},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ACCOUNT_NOT_AUTHORIZED",
                "message": (
                    "No DFMS account found for this email. Please sign up first."
                ),
            },
        )

    if user.firebase_uid is None:
        user.firebase_uid = identity.uid
        access_engine.revoke_user_sessions(db, user_id=user.user_id)
        # Retire any legacy local password before allowing the linked identity to sign in.
        user.password_hash = access_engine.hash_password(secrets.token_urlsafe(32))
        db.flush()
    session, refresh_token = access_engine.create_refresh_session(
        db,
        user_id=user.user_id,
    )
    token = access_engine.create_access_token(
        user.user_id,
        session_id=session.session_id,
    )
    record_audit_event(
        db,
        action="login_succeeded",
        resource_type="authentication_session",
        actor_user_id=user.user_id,
        resource_id=session.session_id,
        ip_address=client_ip,
        request_id=request_id,
        details={"provider": "firebase", "role": user.role},
    )
    db.commit()
    _set_refresh_cookie(response, refresh_token, http_request)
    return FirebaseAuthResponse(
        access_token=token,
        user=UserResponse(
            user_id=str(user.user_id),
            username=user.username,
            email=user.email,
            role=user.role,
        ),
    )


@router.post(
    "/firebase/register",
    status_code=status.HTTP_201_CREATED,
    response_model=FirebaseAuthResponse,
)
def firebase_register(
    http_request: Request,
    response: Response,
    payload: FirebaseRegisterRequest,
    db: Session = Depends(get_db),
) -> FirebaseAuthResponse:
    request_id, client_ip = request_context_values(http_request)
    try:
        identity = verify_firebase_id_token(payload.id_token)
    except FirebaseNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "FIREBASE_NOT_CONFIGURED",
                "message": str(exc),
            },
        ) from exc
    except FirebaseVerificationUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "FIREBASE_VERIFICATION_UNAVAILABLE",
                "message": str(exc),
            },
        ) from exc
    except FirebaseTokenInvalidError as exc:
        record_audit_event(
            db,
            action="firebase_registration_failed",
            resource_type="authentication",
            ip_address=client_ip,
            request_id=request_id,
            details={"reason": "invalid_firebase_token"},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
            detail={
                "code": "INVALID_FIREBASE_TOKEN",
                "message": "Firebase authentication token is invalid or expired.",
            },
        ) from exc

    existing = db.scalar(select(User).where(User.email == identity.email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ACCOUNT_ALREADY_EXISTS",
                "message": "An account with this email already exists. Please sign in.",
            },
        )

    raw_username = (payload.username or "").strip()
    if raw_username:
        candidate_username = raw_username
        if db.scalar(select(User).where(User.username == candidate_username)) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "USERNAME_TAKEN",
                    "message": "That username is already taken. Choose another one.",
                },
            )
    else:
        base_name = re.sub(r"[^a-zA-Z0-9._-]", "_", identity.email.split("@")[0])[:80] or "user"
        if len(base_name) < 3:
            base_name = f"{base_name}_dfms"
        candidate_username = base_name
        suffix = 1
        while db.scalar(select(User).where(User.username == candidate_username)) is not None:
            candidate_username = f"{base_name}_{suffix}"
            suffix += 1

    assigned_role = "admin" if is_configured_admin_email(identity.email) and identity.email_verified else "viewer"
    user = User(
        username=candidate_username,
        firebase_uid=identity.uid,
        email=identity.email,
        password_hash=access_engine.hash_password(secrets.token_urlsafe(32)),
        role=assigned_role,
    )
    db.add(user)
    db.flush()

    session, refresh_token = access_engine.create_refresh_session(
        db,
        user_id=user.user_id,
    )
    token = access_engine.create_access_token(
        user.user_id,
        session_id=session.session_id,
    )
    record_audit_event(
        db,
        action="registration_succeeded",
        resource_type="user",
        actor_user_id=user.user_id,
        resource_id=user.user_id,
        ip_address=client_ip,
        request_id=request_id,
        details={"provider": "firebase", "role": user.role},
    )
    db.commit()
    _set_refresh_cookie(response, refresh_token, http_request)
    return FirebaseAuthResponse(
        access_token=token,
        user=UserResponse(
            user_id=str(user.user_id),
            username=user.username,
            email=user.email,
            role=user.role,
        ),
    )


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    http_request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    refresh_token = http_request.cookies.get(_REFRESH_COOKIE_NAME)
    request_id, client_ip = request_context_values(http_request)
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_REFRESH_TOKEN", "message": "Refresh token is required."},
        )

    session, replacement_token, reused = access_engine.rotate_refresh_session(
        db,
        refresh_token=refresh_token,
    )
    if session is None or replacement_token is None:
        if reused:
            record_audit_event(
                db,
                action="refresh_token_reuse_detected",
                resource_type="authentication",
                ip_address=client_ip,
                request_id=request_id,
            )
        db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "INVALID_REFRESH_TOKEN",
                "message": "Refresh token is invalid, expired, or revoked.",
            },
        )

    user = db.get(User, session.user_id)
    if user is None or user.suspended_at is not None:
        db.rollback()
        raise HTTPException(401, detail={"code": "INVALID_REFRESH_TOKEN", "message": "This account is unavailable."})

    record_audit_event(
        db,
        action="refresh_token_rotated",
        resource_type="authentication_session",
        actor_user_id=session.user_id,
        resource_id=session.session_id,
        ip_address=client_ip,
        request_id=request_id,
    )
    db.commit()
    _set_refresh_cookie(response, replacement_token, http_request)
    return TokenResponse(
        access_token=access_engine.create_access_token(
            session.user_id,
            session_id=session.session_id,
        )
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    http_request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    refresh_token = http_request.cookies.get(_REFRESH_COOKIE_NAME)
    request_id, client_ip = request_context_values(http_request)
    claims = access_engine.decode_access_token_claims(http_request.headers["authorization"].split()[1])
    if claims.session_id is not None:
        access_engine.revoke_session_by_id(db, session_id=claims.session_id, user_id=user.user_id)
    if refresh_token:
        access_engine.revoke_refresh_session(db, refresh_token=refresh_token)
    record_audit_event(
        db,
        action="logout",
        resource_type="user",
        actor_user_id=user.user_id,
        resource_id=user.user_id,
        ip_address=client_ip,
        request_id=request_id,
    )
    db.commit()
    _clear_refresh_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=UserResponse)
def get_me(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse(
        user_id=str(user.user_id),
        username=user.username,
        email=user.email,
        role=user.role,
    )


class PasswordRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=4096, repr=False)
    remember: bool = False


class PasswordRegistration(PasswordRequest):
    username: str = Field(min_length=3, max_length=100)


class ResetRequest(BaseModel):
    email: EmailStr


def _firebase_password(operation: str, email: str, password: str = "") -> str:
    key = os.getenv("FIREBASE_API_KEY", "").strip()
    unavailable = HTTPException(503, detail={
        "code": "AUTH_UNAVAILABLE", "message": "Authentication service unavailable.",
    })
    if not key:
        raise unavailable
    body = {"email": email}
    if operation == "sendOobCode":
        body["requestType"] = "PASSWORD_RESET"
    else:
        body.update(password=password, returnSecureToken=True)

    # Fixed HTTPS destination, no redirects or request-URL logging.
    conn = http.client.HTTPSConnection("identitytoolkit.googleapis.com", timeout=10)
    try:
        conn.request("POST", "/v1/accounts:" + operation + "?" + urlencode({"key": key}),
                     json.dumps(body), {"Content-Type": "application/json"})
        result = conn.getresponse()
        data = json.loads(result.read(131072))
    except (OSError, http.client.HTTPException, ValueError):
        raise unavailable from None
    finally:
        conn.close()
    if not isinstance(data, dict):
        raise unavailable
    if result.status == 200:
        if operation == "sendOobCode":
            return ""
        token = data.get("idToken")
        if isinstance(token, str) and 0 < len(token) <= 8192:
            return token
        raise unavailable

    error = data.get("error")
    code = str(error.get("message", "")).split(" :")[0] if isinstance(error, dict) else ""
    if result.status == 429 or code == "TOO_MANY_ATTEMPTS_TRY_LATER":
        raise HTTPException(429, detail={"code": "RATE_LIMITED", "message": "Try again later."})
    if operation == "sendOobCode" and code == "EMAIL_NOT_FOUND":
        return ""
    if operation == "signUp" and code == "EMAIL_EXISTS":
        # Resume interrupted registration only after proving password ownership.
        return _firebase_password("signInWithPassword", email, password)
    if code in {"WEAK_PASSWORD", "PASSWORD_DOES_NOT_MEET_REQUIREMENTS"}:
        raise HTTPException(400, detail={"code": "WEAK_PASSWORD", "message": "Choose a stronger password."})
    if code in {"INVALID_LOGIN_CREDENTIALS", "INVALID_PASSWORD", "EMAIL_NOT_FOUND", "USER_DISABLED"}:
        raise HTTPException(401, detail={"code": "INVALID_CREDENTIALS", "message": "Email or password is incorrect."})
    raise unavailable


@router.post("/password", response_model=FirebaseAuthResponse)
def password_login(http_request: Request, response: Response, payload: PasswordRequest,
                   db: Session = Depends(get_db)) -> FirebaseAuthResponse:
    token = _firebase_password("signInWithPassword", str(payload.email), payload.password)
    http_request.state.remember = payload.remember
    response.headers["Cache-Control"] = "no-store"
    return firebase_login(http_request, response, FirebaseLoginRequest(id_token=token), db)


@router.post("/password/register", response_model=FirebaseAuthResponse, status_code=201)
def password_register(http_request: Request, response: Response, payload: PasswordRegistration,
                      db: Session = Depends(get_db)) -> FirebaseAuthResponse:
    token = _firebase_password("signUp", str(payload.email), payload.password)
    http_request.state.remember = payload.remember
    response.headers["Cache-Control"] = "no-store"
    identity = FirebaseRegisterRequest(id_token=token, username=payload.username)
    return firebase_register(http_request, response, identity, db)


@router.post("/password/reset", status_code=204)
def password_reset(payload: ResetRequest) -> Response:
    _firebase_password("sendOobCode", str(payload.email))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
