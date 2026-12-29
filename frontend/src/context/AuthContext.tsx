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
import {
  ApiError,
  passwordSession,
  logoutDfms,
  refreshSession,
  fetchCurrentUser,
  type DfmsRole,
  type DfmsUser,
} from "../lib/api";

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

  return "An unexpected authentication error occurred.";
}

export function getRedirectPathForRole(role: DfmsRole): string {
  return role === "admin" ? "/admin" : "/app";
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("initializing");
  const [user, setUser] = useState<DfmsUser | null>(null);
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const accessTokenRef = useRef<string | null>(null);
  accessTokenRef.current = accessToken;

  useEffect(() => {
    let active = true;
    // Avoid a second refresh during React development effect replay.
    const timer = window.setTimeout(async () => {
      try {
        const token = await refreshSession();
        const current = await fetchCurrentUser(token);
        if (!active) return;
        setUser(current);
        setAccessToken(token);
        setStatus("authenticated");
      } catch {
        if (active) setStatus("unauthenticated");
      }
    }, 0);
    return () => { active = false; window.clearTimeout(timer); };
  }, []);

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

  const signIn = useCallback(async (
    email: string, password: string, rememberMe: boolean, username?: string,
  ) => {
    try {
      const session = await passwordSession(email, password, rememberMe, username);
      setAccessToken(session.access_token);
      setUser(session.user);
      setStatus("authenticated");
      return session.user;
    } catch (error) {
      throw new Error(mapFirebaseAuthError(error));
    }
  }, []);

  const signUp = useCallback((
    username: string, email: string, password: string, rememberMe: boolean,
  ) => signIn(email, password, rememberMe, username), [signIn]);

  const signOut = useCallback(async () => {
    const currentToken = accessTokenRef.current;
    setAccessToken(null);
    setUser(null);
    setStatus("unauthenticated");
    await logoutDfms(currentToken);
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
