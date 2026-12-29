import logging
import os
import re
from asyncio import timeout
from dataclasses import dataclass
from hashlib import sha256
from ipaddress import IPv6Address, IPv6Network, ip_address
from time import monotonic
from typing import Protocol
from uuid import UUID

import jwt
from prometheus_client import Counter
from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

if __package__ == "backend.api":
    from ..database.session import read_only_recovery
    from ..engines.access import access_engine
    from ..observability import client_ip_for_request
else:
    from database.session import read_only_recovery
    from engines.access import access_engine
    from observability import client_ip_for_request


_LOGGER = logging.getLogger(__name__)
_ADMISSION_DECISIONS = Counter(
    "dfms_admission_decisions_total",
    "API admission decisions by bounded request class and outcome",
    ["policy", "outcome"],
)
_RETRY_WHEN_UNAVAILABLE = 5
_REDIS_UNAVAILABLE = (RedisError, OSError, TimeoutError)
_RECOVERY_AUTH_WRITES = {
    "/api/auth/login", "/api/auth/firebase", "/api/auth/password", "/api/auth/refresh", "/api/auth/logout",
}
_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# A rejected request never consumes another bucket. Use Redis time so replicas
# share a refill clock. Keys expire once a bucket would be entirely replenished.
_RESERVE_TOKENS = """
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)
local has_bytes = #ARGV > #KEYS + 1
local remaining = {}
local updated = {}
local retry = 0
local global_limited = 0
local byte_limited = 0
local costs = {}
local windows = {}
for i, key in ipairs(KEYS) do
    local capacity = tonumber(ARGV[i + 1])
    local byte_bucket = has_bytes and i == #KEYS
    local window = tonumber(byte_bucket and ARGV[#KEYS + 2] or ARGV[1])
    local cost = byte_bucket and tonumber(ARGV[#KEYS + 3]) or 1
    costs[i] = cost
    windows[i] = window
    local state = redis.call('HMGET', key, 'remaining', 'updated')
    local previous = tonumber(state[2]) or now
    local refill = capacity / window
    remaining[i] = math.min(capacity, (tonumber(state[1]) or capacity) +
                            math.max(now - previous, 0) * refill)
    updated[i] = math.max(now, previous)
    if remaining[i] < cost then
        local wait = (cost - remaining[i]) / refill + updated[i] - now
        retry = math.max(retry, math.ceil(wait / 1000))
        if i == 1 then
            global_limited = 1
        elseif byte_bucket then
            byte_limited = 1
        end
    end
end
if retry == 0 then
    for i, key in ipairs(KEYS) do
        redis.call('HSET', key, 'remaining', remaining[i] - costs[i], 'updated', updated[i])
        redis.call('PEXPIRE', key, windows[i] + updated[i] - now)
    end
end
if has_bytes then
    return {retry, global_limited, byte_limited}
end
return {retry, global_limited}
"""


@dataclass(frozen=True)
class RatePolicy:
    name: str
    limit: int
    window_seconds: int
    authenticated: bool = False
    transfer: str | None = None


@dataclass(frozen=True)
class RateDecision:
    retry_after: int = 0
    global_limited: bool = False
    byte_limited: bool = False


@dataclass(frozen=True)
class UploadByteCharge:
    capacity: int
    refill_seconds: int
    amount: int


@dataclass(frozen=True)
class AdmissionDecisionCount:
    policy: str
    outcome: str
    count: int


@dataclass(frozen=True)
class TransferSlotUsage:
    transfer: str
    active: int
    limit: int


def admission_decision_counts() -> list[AdmissionDecisionCount]:
    counts = [
        AdmissionDecisionCount(sample.labels["policy"], sample.labels["outcome"], int(sample.value))
        for metric in _ADMISSION_DECISIONS.collect()
        for sample in metric.samples
        if sample.name.endswith("_total")
    ]
    return sorted(counts, key=lambda count: (count.policy, count.outcome))


class RateLimiter(Protocol):
    async def admit(
        self, policy: RatePolicy, *, client_ip: str | None, user_id: UUID | None,
        byte_charge: UploadByteCharge | None = None,
    ) -> RateDecision: ...

    async def aclose(self) -> None: ...


class RedisRateLimiter:
    def __init__(self, redis: Redis, *, deadline: float = 2.0, cooldown: float = 5.0) -> None:
        if deadline <= 0 or cooldown <= 0:
            raise ValueError("Redis admission deadline and cooldown must be positive")
        self._redis = redis
        self._reserve = redis.register_script(_RESERVE_TOKENS)
        self._deadline = deadline
        self._cooldown = cooldown
        self._next_probe: float | None = None
        self._probe_running = False
        self._circuit_epoch = 0

    @classmethod
    def from_env(cls) -> "RedisRateLimiter":
        url = os.getenv("REDIS_URL")
        if not url:
            raise RuntimeError("REDIS_URL must be configured")
        connect_timeout = float(os.getenv("REDIS_CONNECT_TIMEOUT_SECONDS", "1"))
        socket_timeout = float(os.getenv("REDIS_SOCKET_TIMEOUT_SECONDS", "1"))
        redis = Redis.from_url(
            url,
            socket_connect_timeout=connect_timeout,
            socket_timeout=socket_timeout,
            max_connections=int(os.getenv("REDIS_MAX_CONNECTIONS", "20")),
            decode_responses=True,
        )
        return cls(
            redis,
            deadline=connect_timeout + socket_timeout,
            cooldown=float(os.getenv("REDIS_CIRCUIT_COOLDOWN_SECONDS", "5")),
        )

    async def admit(
        self, policy: RatePolicy, *, client_ip: str | None, user_id: UUID | None,
        byte_charge: UploadByteCharge | None = None,
    ) -> RateDecision:
        probe_at = self._next_probe
        probing = probe_at is not None
        epoch = self._circuit_epoch
        if probing:
            if self._probe_running or monotonic() < probe_at:
                raise AdmissionCircuitOpen
            self._probe_running = True

        prefix = f"dfms:rate:v2:{{{policy.name}}}"
        if byte_charge is not None:
            # Keep both upload routes and the shared byte bucket in one Redis slot.
            prefix = f"dfms:rate:v2:{{upload-ingress}}:{policy.name}"
        keys = [f"{prefix}:global", f"{prefix}:ip:{_ip_bucket(client_ip)}"]
        # A shared class budget bounds both admitted load and bucket cardinality.
        # Authenticated classes leave additional room for users sharing an IP.
        capacities = [policy.limit * 20, policy.limit * (4 if policy.authenticated else 1)]
        if user_id is not None:
            keys.append(f"{prefix}:user:{user_id}")
            capacities.append(policy.limit)
        args = [policy.window_seconds * 1000, *capacities]
        if byte_charge is not None:
            keys.append(f"dfms:rate:v2:{{upload-ingress}}:bytes:{user_id}")
            args.extend((byte_charge.capacity, byte_charge.refill_seconds * 1000, byte_charge.amount))
        try:
            async with timeout(self._deadline):
                retry_after, global_limited, *byte_limited = await self._reserve(keys=keys, args=args)
        except _REDIS_UNAVAILABLE:
            if epoch == self._circuit_epoch:
                self._next_probe = monotonic() + self._cooldown
                self._circuit_epoch += 1
                _LOGGER.warning("admission_redis_circuit_open")
            raise
        else:
            if probing:
                self._next_probe = None
                self._circuit_epoch += 1
                _LOGGER.info("admission_redis_circuit_closed")
            return RateDecision(int(retry_after), bool(global_limited), bool(byte_limited and byte_limited[0]))
        finally:
            if probing:
                self._probe_running = False

    async def ping(self) -> bool:
        async with timeout(self._deadline):
            return bool(await self._redis.ping())

    async def aclose(self) -> None:
        await self._redis.aclose()


class AdmissionCircuitOpen(RuntimeError):
    pass


def _ip_bucket(value: str | None) -> str:
    if not value:
        return "unknown"
    try:
        address = ip_address(value)
    except ValueError:
        return "unknown"
    if isinstance(address, IPv6Address):
        canonical = str(address.ipv4_mapped or IPv6Network((address, 64), strict=False))
    else:
        canonical = str(address)
    return sha256(canonical.encode("ascii")).hexdigest()[:32]


_LOGIN = RatePolicy("login", 10, 60)
_REGISTRATION = RatePolicy("register", 5, 3600)
_REFRESH = RatePolicy("refresh", 20, 60)
_AUTH_WRITE = RatePolicy("auth-write", 30, 60, authenticated=True)
_METADATA_READ = RatePolicy("metadata-read", 120, 60, authenticated=True)
_METADATA_WRITE = RatePolicy("metadata-write", 60, 60, authenticated=True)
_UPLOAD = RatePolicy("upload", 10, 3600, authenticated=True, transfer="upload")
_UPLOAD_START = RatePolicy("start-upload", 60, 60, authenticated=True)
_UPLOAD_STATUS = RatePolicy("upload-status", 120, 60, authenticated=True)
_UPLOAD_TRANSFER = RatePolicy("upload-transfer", 300, 60, authenticated=True, transfer="upload")
_VERSION_RESTORE = RatePolicy("version-restore", 30, 60, authenticated=True, transfer="upload")
_DOWNLOAD = RatePolicy("download", 120, 60, authenticated=True, transfer="download")
_ADMIN = RatePolicy("admin-api", 60, 60, authenticated=True)
_HEALTH_PATHS = {"/api/health", "/api/health/live", "/api/health/ready", "/api/health/dependencies"}


def rate_policy(method: str, path: str) -> RatePolicy | None:
    path = path.rstrip("/")
    if method == "OPTIONS" or not path.startswith("/api/") or path in _HEALTH_PATHS:
        return None
    if path in {"/api/auth/login", "/api/auth/firebase", "/api/auth/password"}:
        return _LOGIN
    if path in {"/api/auth/register", "/api/auth/firebase/register", "/api/auth/password/register", "/api/auth/password/reset"}:
        return _REGISTRATION
    if path == "/api/auth/refresh":
        return _REFRESH
    if path == "/api/auth/logout":
        return _AUTH_WRITE
    if path == "/api/files/upload":
        return _UPLOAD
    if method == "POST" and path == "/api/uploads":
        return _UPLOAD_START
    if path.startswith("/api/uploads/"):
        return _UPLOAD_STATUS if method in {"GET", "HEAD"} else _UPLOAD_TRANSFER
    if path.startswith("/api/files/"):
        if path.endswith("/download"):
            return _DOWNLOAD
        if method == "POST" and "/versions/" in path and path.endswith("/restore"):
            return _VERSION_RESTORE
    if path.startswith(("/api/admin/", "/api/nodes/")) or path in {"/api/admin", "/api/nodes"}:
        return _ADMIN
    return _METADATA_READ if method in {"GET", "HEAD"} else _METADATA_WRITE


def _verified_subject(request: Request) -> UUID | None:
    scheme, _, credential = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not credential or len(credential) > 4096:
        return None
    try:
        return access_engine.decode_access_token_claims(credential).user_id
    except (jwt.InvalidTokenError, ValueError):
        return None


def _upload_request_has_body(request: Request) -> bool:
    path = request.url.path.rstrip("/")
    return (request.method == "POST" and path == "/api/files/upload") or (
        request.method == "PUT" and re.fullmatch(r"/api/uploads/[^/]+/parts/[^/]+", path) is not None
    )


class AdmissionMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._read_only = read_only_recovery()
        self._upload_byte_capacity = int(os.getenv("UPLOAD_USER_BYTE_CAPACITY", "0"))
        self._upload_byte_refill = int(os.getenv("UPLOAD_USER_BYTE_REFILL_SECONDS", "60"))
        if not 0 <= self._upload_byte_capacity < 2**53 or not 1 <= self._upload_byte_refill <= 86400:
            raise ValueError("Upload byte capacity or refill interval is outside the supported range")
        self._transfer_caps = {"upload": 4, "download": 8}
        self._active_transfers = dict.fromkeys(self._transfer_caps, 0)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        request.state.recovery_read_only = self._read_only
        path = request.url.path
        if request.method == "GET" and path.rstrip("/") == "/api/admin/admission":
            request.state.admission_slots = self._transfer_slot_usage
        policy = rate_policy(request.method, path)
        if policy is None:
            await self.app(scope, receive, send)
            return
        if (
            self._read_only and request.method in _MUTATING_METHODS
            and request.url.path.rstrip("/") not in _RECOVERY_AUTH_WRITES
        ):
            response = self._reject(
                request, policy, 503, "RECOVERY_READ_ONLY",
                "Changes are temporarily paused for recovery.", 60,
            )
            await response(scope, receive, send)
            return

        user_id = _verified_subject(request) if policy.authenticated else None
        if self._upload_byte_capacity and user_id is not None and _upload_request_has_body(request):
            lengths = request.headers.getlist("content-length")
            if (
                len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit()
                or "transfer-encoding" in request.headers
            ):
                response = self._reject(
                    request, policy, 411, "UPLOAD_LENGTH_REQUIRED",
                    "A Content-Length header is required for uploads.",
                )
                await response(scope, receive, send)
                return
            length = lengths[0].lstrip("0") or "0"
            if len(length) > 16 or int(length) > self._upload_byte_capacity:
                response = self._reject(
                    request, policy, 413, "UPLOAD_BYTE_CAPACITY_EXCEEDED",
                    "This request exceeds the upload byte limit.",
                )
                await response(scope, receive, send)
                return
            if self._active_transfers["upload"] >= self._transfer_caps["upload"]:
                response = self._reject(
                    request, policy, 503, "TRANSFER_CAPACITY_EXHAUSTED",
                    "File transfers are temporarily busy.", _RETRY_WHEN_UNAVAILABLE,
                )
                await response(scope, receive, send)
                return
            charge = UploadByteCharge(self._upload_byte_capacity, self._upload_byte_refill, int(length))
            self._active_transfers["upload"] += 1
            try:
                await self._admit(request, policy, user_id, scope, receive, send, byte_charge=charge)
            finally:
                self._active_transfers["upload"] -= 1
            return
        await self._admit(request, policy, user_id, scope, receive, send)

    async def _admit(
        self, request: Request, policy: RatePolicy, user_id: UUID | None,
        scope: Scope, receive: Receive, send: Send, *, byte_charge: UploadByteCharge | None = None,
    ) -> None:
        limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
        decision = None
        if limiter is not None:
            client_ip = getattr(request.state, "client_ip", None) or client_ip_for_request(request)
            try:
                if byte_charge is None:
                    decision = await limiter.admit(policy, client_ip=client_ip, user_id=user_id)
                else:
                    decision = await limiter.admit(
                        policy, client_ip=client_ip, user_id=user_id, byte_charge=byte_charge,
                    )
            except AdmissionCircuitOpen:
                pass
            except _REDIS_UNAVAILABLE:
                _LOGGER.warning("rate_limit_backend_unavailable policy=%s", policy.name)
        if decision is None:
            response = self._reject(
                request, policy, 503, "RATE_LIMIT_UNAVAILABLE",
                "Request protection is temporarily unavailable.", _RETRY_WHEN_UNAVAILABLE,
            )
        elif decision.global_limited:
            response = self._reject(
                request, policy, 503, "RATE_CAPACITY_EXHAUSTED",
                "This service is temporarily busy.", decision.retry_after,
            )
        elif decision.byte_limited:
            response = self._reject(
                request, policy, 429, "UPLOAD_BYTE_RATE_EXCEEDED",
                "Upload byte budget is temporarily exhausted.", decision.retry_after,
            )
        elif decision.retry_after:
            response = self._reject(
                request, policy, 429, "RATE_LIMIT_EXCEEDED",
                "Too many requests.", decision.retry_after,
            )
        elif (
            byte_charge is None and policy.transfer
            and self._active_transfers[policy.transfer] >= self._transfer_caps[policy.transfer]
        ):
            response = self._reject(
                request, policy, 503, "TRANSFER_CAPACITY_EXHAUSTED",
                "File transfers are temporarily busy.", _RETRY_WHEN_UNAVAILABLE,
            )
        else:
            _ADMISSION_DECISIONS.labels(policy.name, "admitted").inc()
            transfer = policy.transfer if byte_charge is None else None
            if transfer:
                self._active_transfers[transfer] += 1
            try:
                # ASGI returns after the last response body chunk or disconnect.
                await self.app(scope, receive, send)
            finally:
                if transfer:
                    self._active_transfers[transfer] -= 1
            return
        await response(scope, receive, send)

    def _transfer_slot_usage(self) -> list[TransferSlotUsage]:
        return [
            TransferSlotUsage(transfer, self._active_transfers[transfer], limit)
            for transfer, limit in self._transfer_caps.items()
        ]

    @staticmethod
    def _reject(
        request: Request, policy: RatePolicy, status: int, code: str,
        message: str, retry_after: int | None = None,
    ) -> JSONResponse:
        _ADMISSION_DECISIONS.labels(policy.name, code.lower()).inc()
        return JSONResponse(
            status_code=status,
            headers={"Retry-After": str(retry_after)} if retry_after is not None else None,
            content={"error": {"code": code, "message": message, "path": request.url.path}},
        )
