import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { FirebaseError } from "firebase/app";
import {
  createUserWithEmailAndPassword,
  onAuthStateChanged,
  signInWithEmailAndPassword,
  signOut as firebaseSignOut,
  type User as FirebaseUser,
} from "firebase/auth";
import {
  ApiError,
  exchangeFirebaseToken,
  logoutDfms,
  registerFirebaseAccount,
  refreshSession,
  fetchCurrentUser,
  type DfmsRole,
  type DfmsUser,
} from "../lib/api";
import {
  applyAuthPersistence,
  firebaseApp,
  firebaseAuth,
  isFirebaseConfigured,
} from "../lib/firebase";

type AuthStatus = "initializing" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  status: AuthStatus;
  user: DfmsUser | null;
  accessToken: string | null;
  signIn: (
    email: string,
    password: string,
    rememberMe: boolean,
  ) => Promise<DfmsUser>;
  signUp: (
    username: string,
    email: string,
    password: string,
    rememberMe: boolean,
  ) => Promise<DfmsUser>;
  signOut: () => Promise<void>;
  getRedirectPath: (role: DfmsRole) => string;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function sanitizeAuthLogValue(value: string, password: string): string {
  let sanitized = value;
  for (const secret of [password, firebaseApp?.options.apiKey ?? ""]) {
    if (secret) {
      sanitized = sanitized.split(secret).join("[REDACTED]");
    }
  }
  return sanitized
    .replace(/([?&](?:key|token|idtoken|access_token)=)[^&\s)]+/gi, "$1[REDACTED]")
    .replace(/(Bearer\s+)[^\s]+/gi, "$1[REDACTED]");
}

function logAuthFailure(
  error: unknown,
  password: string,
  stage: string,
): void {
  const details: {
    status?: number;
    code?: string;
    name?: string;
    message: string;
    stack?: string;
  } =
    error instanceof FirebaseError
      ? { code: error.code, message: error.message, stack: error.stack }
      : error instanceof ApiError
        ? {
            status: error.status,
            code: error.code,
            message: error.message,
            stack: error.stack,
          }
        : error instanceof Error
          ? {
              name: error.name,
              message: error.message,
              stack: error.stack,
            }
          : { message: String(error) };

  console.error(`[DFMS] ${stage} failed`, {
    ...details,
    message: sanitizeAuthLogValue(details.message, password),
    stack: details.stack
      ? sanitizeAuthLogValue(details.stack, password)
      : undefined,
  });
}

async function submitIdentity<T>(
  user: FirebaseUser,
  exchange: (token: string) => Promise<T>,
): Promise<T> {
  const token = await user.getIdToken();
  try {
    return await exchange(token);
  } catch (error) {
    // Retry only a definitive rejection before any profile or session was committed.
    if (!(error instanceof ApiError && error.status === 401 && error.code === "INVALID_FIREBASE_TOKEN")) {
      throw error;
    }
    const refreshed = await user.getIdToken(true);
    await new Promise(resolve => window.setTimeout(resolve, 1500));
    return exchange(refreshed);
  }
}

function mapFirebaseAuthError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "INVALID_FIREBASE_TOKEN") {
      return "DFMS could not verify your sign-in. Retry with the same email and password.";
    }
    if (error.code === "VERIFY_EMAIL") return error.message;
    if (error.code === "FIREBASE_NOT_CONFIGURED") {
      return "Firebase authentication is not configured on the server. Please contact an administrator.";
    }
    if (error.status === 403 || error.code === "ACCOUNT_NOT_AUTHORIZED") {
      return "Access denied. If signup was interrupted, use Create Account again with the same email and password. Otherwise contact an administrator.";
    }
    if (error.status === 429) {
      return "Too many sign-in attempts. Please wait a moment and try again.";
    }
    if (error.status === 502 || error.status === 503 || error.status === 504) {
      return "Authentication service is temporarily unavailable. Please try again.";
    }
    return error.message;
  }

  if (error instanceof FirebaseError) {
    if (
      error.code === "auth/invalid-api-key" ||
      error.code.startsWith("auth/api-key-not-valid")
    ) {
      return "Firebase configuration is invalid. Please contact the site administrator.";
    }

    switch (error.code) {
      case "auth/invalid-credential":
      case "auth/wrong-password":
      case "auth/user-not-found":
        return "Invalid email address or password.";
      case "auth/invalid-email":
        return "Please enter a valid email address.";
      case "auth/user-disabled":
        return "This account has been disabled. Contact an administrator.";
      case "auth/email-already-in-use":
        return "An account with this email already exists. Please sign in instead.";
      case "auth/weak-password":
        return "Password is too weak. Use at least 8 characters with letters and numbers.";
      case "auth/operation-not-allowed":
        return "Email and password sign-up is currently disabled. Please contact the site administrator.";
      case "auth/unauthorized-domain":
        return "This website domain is not authorized for sign-up. Please contact the site administrator.";
      case "auth/too-many-requests":
        return "Too many failed attempts. Please wait a moment before retrying.";
      case "auth/network-request-failed":
        return "Network connection failed. Check your connection and try again.";
      default:
        return "Firebase authentication failed. Please try again or contact support.";
    }
  }

  if (error instanceof Error && error.message) {
    return error.message;
  }
  return "An unexpected authentication error occurred.";
}

export function getRedirectPathForRole(role: DfmsRole): string {
  return role === "admin" ? "/admin" : "/app";
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>(
    isFirebaseConfigured ? "initializing" : "unauthenticated",
  );
  const [user, setUser] = useState<DfmsUser | null>(null);
  const [accessToken, setAccessToken] = useState<string | null>(null);

  // Prevents onAuthStateChanged from racing with an active signIn() call.
  const isManualSignInRef = useRef(false);
  const accessTokenRef = useRef<string | null>(null);
  accessTokenRef.current = accessToken;

  const verifyWithBackend = useCallback(async (fbUser: FirebaseUser) => {
    const session = await submitIdentity(fbUser, exchangeFirebaseToken);
    setAccessToken(session.access_token);
    setUser(session.user);
    setStatus("authenticated");
    return session.user;
  }, []);

  useEffect(() => {
    if (!firebaseAuth) {
      setStatus("unauthenticated");
      return;
    }

    const unsubscribe = onAuthStateChanged(firebaseAuth, async (fbUser) => {
      if (isManualSignInRef.current) {
        return;
      }

      if (!fbUser) {
        setUser(null);
        setAccessToken(null);
        setStatus("unauthenticated");
        return;
      }

      try {
        await verifyWithBackend(fbUser);
      } catch {
        // Backend rejected or session invalid — clear Firebase state cleanly.
        try {
          await firebaseSignOut(firebaseAuth!);
        } catch {
          // Ignore sign-out errors during cleanup.
        }
        setUser(null);
        setAccessToken(null);
        setStatus("unauthenticated");
      }
    });

    return () => unsubscribe();
  }, [verifyWithBackend]);

  useEffect(() => {
    if (!accessToken || !user) return;
    let active = true;
    const timer = setTimeout(async () => {
      try {
        const replacement = await refreshSession();
        const current = await fetchCurrentUser(replacement);
        if (!active) return;
        if (current.user_id !== user.user_id) throw new Error("Account changed");
        setAccessToken(replacement);
        setUser(current);
      } catch {
        if (active) {
          setAccessToken(null);
          setUser(null);
          setStatus("unauthenticated");
        }
      }
    }, 12 * 60 * 1000);
    return () => { active = false; clearTimeout(timer); };
  }, [accessToken, user]);

  const signIn = useCallback(
    async (
      email: string,
      password: string,
      rememberMe: boolean,
    ): Promise<DfmsUser> => {
      if (!firebaseAuth || !isFirebaseConfigured) {
        throw new Error("Authentication service is not configured.");
      }

      isManualSignInRef.current = true;
      try {
        await applyAuthPersistence(rememberMe);
        const credential = await signInWithEmailAndPassword(
          firebaseAuth,
          email.trim(),
          password,
        );

        const session = await submitIdentity(credential.user, exchangeFirebaseToken);
        setAccessToken(session.access_token);
        setUser(session.user);
        setStatus("authenticated");
        return session.user;
      } catch (error) {
        logAuthFailure(
          error,
          password,
          error instanceof FirebaseError
            ? "Firebase Authentication"
            : "Backend sign-in",
        );
        // Ensure no dangling Firebase session remains if backend denies access.
        if (firebaseAuth.currentUser) {
          try {
            await firebaseSignOut(firebaseAuth);
          } catch {
            // Ignore cleanup failure.
          }
        }
        setAccessToken(null);
        setUser(null);
        setStatus("unauthenticated");
        throw new Error(mapFirebaseAuthError(error));
      } finally {
        isManualSignInRef.current = false;
      }
    },
    [],
  );

  const signUp = useCallback(
    async (
      username: string,
      email: string,
      password: string,
      rememberMe: boolean,
    ): Promise<DfmsUser> => {
      if (!firebaseAuth || !isFirebaseConfigured) {
        throw new Error("Authentication service is not configured.");
      }

      isManualSignInRef.current = true;
      let createdUser: FirebaseUser | null = null;
      try {
        await applyAuthPersistence(rememberMe);
        try {
          createdUser = (await createUserWithEmailAndPassword(firebaseAuth, email.trim(), password)).user;
        } catch (error) {
          if (!(error instanceof FirebaseError && error.code === "auth/email-already-in-use")) {
            throw error;
          }
          // An earlier attempt may have created only the Firebase identity.
          // Require its password. The registration API still rejects existing profiles.
          createdUser = (await signInWithEmailAndPassword(firebaseAuth, email.trim(), password)).user;
        }
        const session = await submitIdentity(createdUser, token => registerFirebaseAccount(token, username));
        setAccessToken(session.access_token);
        setUser(session.user);
        setStatus("authenticated");
        return session.user;
      } catch (error) {
        logAuthFailure(
          error,
          password,
          error instanceof FirebaseError
            ? "Firebase Authentication"
            : createdUser
              ? "Backend registration after Firebase account creation"
              : "Account creation",
        );
        // The backend could have committed before a network failure.
        if (createdUser) await firebaseSignOut(firebaseAuth).catch(() => undefined);
        setAccessToken(null);
        setUser(null);
        setStatus("unauthenticated");
        throw new Error(mapFirebaseAuthError(error));
      } finally {
        isManualSignInRef.current = false;
      }
    },
    [],
  );

  const signOut = useCallback(async () => {
    const currentToken = accessTokenRef.current;
    setAccessToken(null);
    setUser(null);
    setStatus("unauthenticated");
    await logoutDfms(currentToken);
    if (firebaseAuth) {
      await firebaseSignOut(firebaseAuth);
    }
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      accessToken,
      signIn,
      signUp,
      signOut,
      getRedirectPath: getRedirectPathForRole,
    }),
    [status, user, accessToken, signIn, signUp, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
