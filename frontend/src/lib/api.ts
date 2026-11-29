export type DfmsRole = "admin" | "manager" | "editor" | "viewer";

export interface DfmsUser {
  user_id: string;
  username: string;
  email: string;
  role: DfmsRole;
}

export interface FirebaseAuthResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: DfmsUser;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
  try {
    const data = await response.json();
    // FastAPI returns errors as { detail: { code, message } }, while some
    // gateways return { error: { code, message } }. Accept both formats so
    // registration failures (for example, Firebase configuration problems)
    // are shown accurately instead of being hidden behind a generic message.
    const err = data?.error ?? data?.detail;
    if (err && typeof err === "object" && typeof err.message === "string") {
      return new ApiError(
        response.status,
        typeof err.code === "string" ? err.code : "API_ERROR",
        err.message,
      );
    }
    if (typeof err === "string" && err.trim()) {
      return new ApiError(response.status, "API_ERROR", err.trim());
    }
    if (Array.isArray(err)) {
      const messages = err
        .map((item) => item?.msg)
        .filter((message): message is string => typeof message === "string");
      if (messages.length) {
        return new ApiError(response.status, "VALIDATION_ERROR", messages.join(" "));
      }
    }
  } catch {
    // Ignore JSON parse failures and fall back to generic error.
  }
  if (response.status === 502 || response.status === 503 || response.status === 504) {
    return new ApiError(
      response.status,
      "SERVICE_UNAVAILABLE",
      "The authentication service is unavailable. Please try again shortly.",
    );
  }
  return new ApiError(
    response.status,
    "API_ERROR",
    "Unable to complete authentication request. Please try again.",
  );
}

export async function exchangeFirebaseToken(
  idToken: string,
): Promise<FirebaseAuthResponse> {
  const response = await fetch("/api/auth/firebase", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ id_token: idToken }),
  });

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as FirebaseAuthResponse;
}

export async function registerFirebaseAccount(
  idToken: string,
  username?: string,
): Promise<FirebaseAuthResponse> {
  const response = await fetch("/api/auth/firebase/register", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      id_token: idToken,
      ...(username && username.trim() ? { username: username.trim() } : {}),
    }),
  });

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as FirebaseAuthResponse;
}

export async function fetchCurrentUser(accessToken: string): Promise<DfmsUser> {
  const response = await fetch("/api/auth/me", {
    method: "GET",
    credentials: "include",
    headers: {
      Authorization: `Bearer ${accessToken}`,
    },
  });

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as DfmsUser;
}

export async function logoutDfms(accessToken: string | null): Promise<void> {
  if (!accessToken) return;
  try {
    await fetch("/api/auth/logout", {
      method: "POST",
      credentials: "include",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
    });
  } catch {
    // Best-effort server revocation during sign-out.
  }
}
