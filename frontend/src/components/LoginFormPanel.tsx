import { useEffect, useState, type FormEvent } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  Lock,
  Mail,
  ShieldCheck,
  User as UserIcon,
} from "lucide-react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { isFirebaseConfigured, requestPasswordReset } from "../lib/firebase";

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function LoginFormPanel() {
  const { signIn, signUp, getRedirectPath, status } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const initialMode =
    searchParams.get("mode") === "signup" ? "signup" : "signin";

  const [mode, setMode] = useState<"signin" | "signup" | "reset">(initialMode);

  useEffect(() => {
    const paramMode = searchParams.get("mode");
    if (paramMode === "signup") {
      setMode("signup");
    } else if (paramMode === "signin") {
      setMode("signin");
    }
  }, [searchParams]);
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [rememberMe, setRememberMe] = useState(true);
  const [showPassword, setShowPassword] = useState(false);

  const [usernameTouched, setUsernameTouched] = useState(false);
  const [emailTouched, setEmailTouched] = useState(false);
  const [passwordTouched, setPasswordTouched] = useState(false);
  const [confirmTouched, setConfirmTouched] = useState(false);
  const [focusedField, setFocusedField] = useState<
    "username" | "email" | "password" | "confirm" | null
  >(null);

  const [isSubmitting, setIsSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [resetSuccess, setResetSuccess] = useState<string | null>(null);
  const [verifiedRole, setVerifiedRole] = useState<string | null>(null);

  const switchMode = (nextMode: "signin" | "signup" | "reset") => {
    setMode(nextMode);
    setFormError(null);
    setResetSuccess(null);
    setUsernameTouched(false);
    setEmailTouched(false);
    setPasswordTouched(false);
    setConfirmTouched(false);
  };

  const usernameError = (() => {
    if (mode !== "signup" || !usernameTouched) return null;
    const trimmed = username.trim();
    if (!trimmed) return "Username is required.";
    if (trimmed.length < 3) return "Username must be at least 3 characters.";
    return null;
  })();

  const emailError = (() => {
    if (!emailTouched) return null;
    if (!email.trim()) return "Email address is required.";
    if (!EMAIL_PATTERN.test(email.trim()))
      return "Enter a valid email address.";
    return null;
  })();

  const passwordError = (() => {
    if (mode === "reset" || !passwordTouched) return null;
    if (!password) return "Password is required.";
    if (mode === "signup" && password.length < 8)
      return "Password must be at least 8 characters.";
    return null;
  })();

  const confirmError = (() => {
    if (mode !== "signup" || !confirmTouched) return null;
    if (!confirmPassword) return "Please confirm your password.";
    if (confirmPassword !== password) return "Passwords do not match.";
    return null;
  })();

  const handleSignInSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (isSubmitting || verifiedRole) return;

    setEmailTouched(true);
    setPasswordTouched(true);
    setFormError(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail || !EMAIL_PATTERN.test(trimmedEmail) || !password) {
      return;
    }

    setIsSubmitting(true);
    try {
      const authenticatedUser = await signIn(trimmedEmail, password, rememberMe);
      setVerifiedRole(authenticatedUser.role);
      const targetPath = getRedirectPath(authenticatedUser.role);
      window.setTimeout(() => {
        navigate(targetPath, { replace: true });
      }, 420);
    } catch (error) {
      setFormError(
        error instanceof Error
          ? error.message
          : "Authentication failed. Please try again.",
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSignUpSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (isSubmitting || verifiedRole) return;

    setUsernameTouched(true);
    setEmailTouched(true);
    setPasswordTouched(true);
    setConfirmTouched(true);
    setFormError(null);

    const trimmedUsername = username.trim();
    const trimmedEmail = email.trim();
    if (
      trimmedUsername.length < 3 ||
      !trimmedEmail ||
      !EMAIL_PATTERN.test(trimmedEmail) ||
      password.length < 8 ||
      confirmPassword !== password
    ) {
      return;
    }

    setIsSubmitting(true);
    try {
      const registeredUser = await signUp(
        trimmedUsername,
        trimmedEmail,
        password,
        rememberMe,
      );
      setVerifiedRole(registeredUser.role);
      const targetPath = getRedirectPath(registeredUser.role);
      window.setTimeout(() => {
        navigate(targetPath, { replace: true });
      }, 420);
    } catch (error) {
      setFormError(
        error instanceof Error
          ? error.message
          : "Account creation failed. Please try again.",
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleResetSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (isSubmitting) return;

    setEmailTouched(true);
    setFormError(null);
    setResetSuccess(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail || !EMAIL_PATTERN.test(trimmedEmail)) {
      return;
    }

    setIsSubmitting(true);
    try {
      await requestPasswordReset(trimmedEmail);
      setResetSuccess(
        "If an account exists for this email, a password reset link has been sent.",
      );
    } catch {
      setFormError("Unable to send password reset email. Please try again.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const isInitializing = status === "initializing";

  return (
    <section
      aria-label="Authentication"
      className="relative flex flex-1 items-center justify-center bg-[#060913] px-5 py-10 sm:px-10 lg:w-[42%] lg:px-12"
    >
      {/* Subtle right-side atmospheric glow */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute top-1/4 right-0 h-80 w-80 rounded-full bg-violet-600/[0.08] blur-[110px]"
      />

      <motion.div
        initial={{ opacity: 0, y: 16, scale: 0.985 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.65, delay: 0.14, ease: [0.22, 1, 0.36, 1] }}
        className="dfms-glass relative w-full max-w-[420px] rounded-2xl p-7 sm:p-9"
      >
        {/* Top luminous hairline accent */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-8 top-0 h-px bg-gradient-to-r from-transparent via-violet-400/50 to-transparent"
        />

        {/* Header */}
        <div className="mb-6">
          <div className="mb-3 inline-flex items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.03] px-2.5 py-1 text-[11px] font-medium text-slate-300">
            <ShieldCheck className="h-3.5 w-3.5 text-violet-400" />
            <span>
              {mode === "reset"
                ? "Account Recovery"
                : mode === "signup"
                  ? "Workspace Provisioning"
                  : "Unified Identity Gateway"}
            </span>
          </div>
          <h2 className="text-2xl font-semibold tracking-tight text-white sm:text-[26px]">
            {mode === "signin"
              ? "Welcome back."
              : mode === "signup"
                ? "Create account."
                : "Reset password."}
          </h2>
          <p className="mt-1.5 text-sm text-slate-400">
            {mode === "signin"
              ? "Sign in to access your distributed workspace."
              : mode === "signup"
                ? "Create an isolated DFMS account for your files."
                : "Enter your workspace email to receive a recovery link."}
          </p>
        </div>

        {/* Mode Switcher (Sign In / Create Account) */}
        {mode !== "reset" && !isInitializing && (
          <div
            role="tablist"
            aria-label="Authentication mode"
            className="mb-6 grid grid-cols-2 rounded-xl border border-white/[0.08] bg-[#070b15]/90 p-1"
          >
            <button
              type="button"
              role="tab"
              aria-selected={mode === "signin"}
              disabled={isSubmitting || Boolean(verifiedRole)}
              onClick={() => switchMode("signin")}
              className={`rounded-lg py-2 text-xs font-medium transition-all ${
                mode === "signin"
                  ? "bg-white/[0.09] text-white shadow-sm"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "signup"}
              disabled={isSubmitting || Boolean(verifiedRole)}
              onClick={() => switchMode("signup")}
              className={`rounded-lg py-2 text-xs font-medium transition-all ${
                mode === "signup"
                  ? "bg-white/[0.09] text-white shadow-sm"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Create Account
            </button>
          </div>
        )}

        {/* Initial Firebase session check overlay */}
        {isInitializing ? (
          <div className="flex flex-col items-center justify-center py-12 text-center">
            <Loader2 className="h-6 w-6 animate-spin text-violet-400" />
            <p className="mt-3 text-sm text-slate-400">
              Restoring secure session…
            </p>
          </div>
        ) : (
          <>
            {!isFirebaseConfigured && (
              <div
                role="alert"
                className="mb-5 flex items-start gap-2.5 rounded-xl border border-amber-500/25 bg-amber-500/10 px-3.5 py-3 text-xs text-amber-200"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>
                  Firebase client configuration is missing. Check environment
                  variables before signing in.
                </span>
              </div>
            )}

            <AnimatePresence mode="wait">
              {formError && (
                <motion.div
                  key="error-banner"
                  role="alert"
                  initial={{ opacity: 0, y: -6, height: 0 }}
                  animate={{ opacity: 1, y: 0, height: "auto" }}
                  exit={{ opacity: 0, y: -6, height: 0 }}
                  transition={{ duration: 0.22 }}
                  className="mb-5 overflow-hidden"
                >
                  <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3.5 py-3 text-xs leading-relaxed text-rose-200">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                    <span>{formError}</span>
                  </div>
                </motion.div>
              )}

              {resetSuccess && (
                <motion.div
                  key="reset-banner"
                  role="status"
                  initial={{ opacity: 0, y: -6, height: 0 }}
                  animate={{ opacity: 1, y: 0, height: "auto" }}
                  exit={{ opacity: 0, y: -6, height: 0 }}
                  transition={{ duration: 0.22 }}
                  className="mb-5 overflow-hidden"
                >
                  <div className="flex items-start gap-2.5 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-3 text-xs leading-relaxed text-emerald-200">
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                    <span>{resetSuccess}</span>
                  </div>
                </motion.div>
              )}

              {verifiedRole && (
                <motion.div
                  key="verified-banner"
                  role="status"
                  initial={{ opacity: 0, scale: 0.97 }}
                  animate={{ opacity: 1, scale: 1 }}
                  className="mb-5 flex items-center gap-2.5 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-3 text-xs text-emerald-200"
                >
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                  <span>
                    Identity verified. Routing to{" "}
                    <span className="font-mono font-medium text-white">
                      {getRedirectPath(verifiedRole)}
                    </span>
                    …
                  </span>
                </motion.div>
              )}
            </AnimatePresence>

            <form
              onSubmit={
                mode === "signin"
                  ? handleSignInSubmit
                  : mode === "signup"
                    ? handleSignUpSubmit
                    : handleResetSubmit
              }
              noValidate
              className="space-y-4"
            >
              {/* Username field (sign-up mode only) */}
              {mode === "signup" && (
                <div>
                  <label
                    htmlFor="dfms-username"
                    className="mb-1.5 block text-xs font-medium tracking-wide text-slate-300"
                  >
                    Username
                  </label>
                  <div
                    className={`relative flex items-center rounded-xl border bg-[#070b15]/90 transition-all duration-200 ${
                      usernameError
                        ? "border-rose-500/60 ring-2 ring-rose-500/15"
                        : focusedField === "username"
                          ? "border-violet-400/70 dfms-luminous-ring"
                          : "border-white/[0.1] hover:border-white/[0.18]"
                    }`}
                  >
                    <UserIcon
                      className={`ml-3.5 h-4 w-4 shrink-0 transition-colors ${
                        focusedField === "username"
                          ? "text-violet-400"
                          : "text-slate-500"
                      }`}
                    />
                    <input
                      id="dfms-username"
                      type="text"
                      autoComplete="username"
                      placeholder="your_handle"
                      value={username}
                      disabled={isSubmitting || Boolean(verifiedRole)}
                      onFocus={() => setFocusedField("username")}
                      onBlur={() => {
                        setFocusedField(null);
                        setUsernameTouched(true);
                      }}
                      onChange={(e) => {
                        setUsername(e.target.value);
                        if (formError) setFormError(null);
                      }}
                      aria-invalid={Boolean(usernameError)}
                      aria-describedby={
                        usernameError ? "dfms-username-error" : undefined
                      }
                      className="w-full bg-transparent px-3 py-3 text-sm text-white placeholder-slate-500 outline-none disabled:opacity-60"
                    />
                  </div>
                  <AnimatePresence>
                    {usernameError && (
                      <motion.p
                        id="dfms-username-error"
                        initial={{ opacity: 0, y: -4 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -4 }}
                        className="mt-1.5 text-xs text-rose-400"
                      >
                        {usernameError}
                      </motion.p>
                    )}
                  </AnimatePresence>
                </div>
              )}

              {/* Email field */}
              <div>
                <label
                  htmlFor="dfms-email"
                  className="mb-1.5 block text-xs font-medium tracking-wide text-slate-300"
                >
                  Email address
                </label>
                <div
                  className={`relative flex items-center rounded-xl border bg-[#070b15]/90 transition-all duration-200 ${
                    emailError
                      ? "border-rose-500/60 ring-2 ring-rose-500/15"
                      : focusedField === "email"
                        ? "border-violet-400/70 dfms-luminous-ring"
                        : "border-white/[0.1] hover:border-white/[0.18]"
                  }`}
                >
                  <Mail
                    className={`ml-3.5 h-4 w-4 shrink-0 transition-colors ${
                      focusedField === "email"
                        ? "text-violet-400"
                        : "text-slate-500"
                    }`}
                  />
                  <input
                    id="dfms-email"
                    type="email"
                    autoComplete="email"
                    inputMode="email"
                    placeholder="name@organization.io"
                    value={email}
                    disabled={isSubmitting || Boolean(verifiedRole)}
                    onFocus={() => setFocusedField("email")}
                    onBlur={() => {
                      setFocusedField(null);
                      setEmailTouched(true);
                    }}
                    onChange={(e) => {
                      setEmail(e.target.value);
                      if (formError) setFormError(null);
                    }}
                    aria-invalid={Boolean(emailError)}
                    aria-describedby={emailError ? "dfms-email-error" : undefined}
                    className="w-full bg-transparent px-3 py-3 text-sm text-white placeholder-slate-500 outline-none disabled:opacity-60"
                  />
                </div>
                <AnimatePresence>
                  {emailError && (
                    <motion.p
                      id="dfms-email-error"
                      initial={{ opacity: 0, y: -4 }}
                      animate={{ opacity: 1, y: 0 }}
                      exit={{ opacity: 0, y: -4 }}
                      className="mt-1.5 text-xs text-rose-400"
                    >
                      {emailError}
                    </motion.p>
                  )}
                </AnimatePresence>
              </div>

              {/* Password field (sign-in and sign-up) */}
              {mode !== "reset" && (
                <div>
                  <div className="mb-1.5 flex items-center justify-between">
                    <label
                      htmlFor="dfms-password"
                      className="block text-xs font-medium tracking-wide text-slate-300"
                    >
                      Password
                    </label>
                    {mode === "signin" && (
                      <button
                        type="button"
                        onClick={() => switchMode("reset")}
                        className="text-xs font-medium text-violet-400 transition-colors hover:text-violet-300 focus:outline-none focus-visible:underline"
                      >
                        Forgot password?
                      </button>
                    )}
                  </div>

                  <div
                    className={`relative flex items-center rounded-xl border bg-[#070b15]/90 transition-all duration-200 ${
                      passwordError
                        ? "border-rose-500/60 ring-2 ring-rose-500/15"
                        : focusedField === "password"
                          ? "border-violet-400/70 dfms-luminous-ring"
                          : "border-white/[0.1] hover:border-white/[0.18]"
                    }`}
                  >
                    <Lock
                      className={`ml-3.5 h-4 w-4 shrink-0 transition-colors ${
                        focusedField === "password"
                          ? "text-violet-400"
                          : "text-slate-500"
                      }`}
                    />
                    <input
                      id="dfms-password"
                      type={showPassword ? "text" : "password"}
                      autoComplete={
                        mode === "signup" ? "new-password" : "current-password"
                      }
                      placeholder={
                        mode === "signup"
                          ? "At least 8 characters"
                          : "Enter your password"
                      }
                      value={password}
                      disabled={isSubmitting || Boolean(verifiedRole)}
                      onFocus={() => setFocusedField("password")}
                      onBlur={() => {
                        setFocusedField(null);
                        setPasswordTouched(true);
                      }}
                      onChange={(e) => {
                        setPassword(e.target.value);
                        if (formError) setFormError(null);
                      }}
                      aria-invalid={Boolean(passwordError)}
                      aria-describedby={
                        passwordError ? "dfms-password-error" : undefined
                      }
                      className="w-full bg-transparent px-3 py-3 text-sm text-white placeholder-slate-500 outline-none disabled:opacity-60"
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((prev) => !prev)}
                      aria-label={showPassword ? "Hide password" : "Show password"}
                      className="mr-2.5 flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-slate-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-400/50"
                    >
                      {showPassword ? (
                        <EyeOff className="h-4 w-4" />
                      ) : (
                        <Eye className="h-4 w-4" />
                      )}
                    </button>
                  </div>
                  <AnimatePresence>
                    {passwordError && (
                      <motion.p
                        id="dfms-password-error"
                        initial={{ opacity: 0, y: -4 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -4 }}
                        className="mt-1.5 text-xs text-rose-400"
                      >
                        {passwordError}
                      </motion.p>
                    )}
                  </AnimatePresence>
                </div>
              )}

              {/* Confirm Password (sign-up mode only) */}
              {mode === "signup" && (
                <div>
                  <label
                    htmlFor="dfms-confirm-password"
                    className="mb-1.5 block text-xs font-medium tracking-wide text-slate-300"
                  >
                    Confirm password
                  </label>
                  <div
                    className={`relative flex items-center rounded-xl border bg-[#070b15]/90 transition-all duration-200 ${
                      confirmError
                        ? "border-rose-500/60 ring-2 ring-rose-500/15"
                        : focusedField === "confirm"
                          ? "border-violet-400/70 dfms-luminous-ring"
                          : "border-white/[0.1] hover:border-white/[0.18]"
                    }`}
                  >
                    <Lock
                      className={`ml-3.5 h-4 w-4 shrink-0 transition-colors ${
                        focusedField === "confirm"
                          ? "text-violet-400"
                          : "text-slate-500"
                      }`}
                    />
                    <input
                      id="dfms-confirm-password"
                      type={showPassword ? "text" : "password"}
                      autoComplete="new-password"
                      placeholder="Re-enter your password"
                      value={confirmPassword}
                      disabled={isSubmitting || Boolean(verifiedRole)}
                      onFocus={() => setFocusedField("confirm")}
                      onBlur={() => {
                        setFocusedField(null);
                        setConfirmTouched(true);
                      }}
                      onChange={(e) => {
                        setConfirmPassword(e.target.value);
                        if (formError) setFormError(null);
                      }}
                      aria-invalid={Boolean(confirmError)}
                      aria-describedby={
                        confirmError ? "dfms-confirm-error" : undefined
                      }
                      className="w-full bg-transparent px-3 py-3 text-sm text-white placeholder-slate-500 outline-none disabled:opacity-60"
                    />
                  </div>
                  <AnimatePresence>
                    {confirmError && (
                      <motion.p
                        id="dfms-confirm-error"
                        initial={{ opacity: 0, y: -4 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -4 }}
                        className="mt-1.5 text-xs text-rose-400"
                      >
                        {confirmError}
                      </motion.p>
                    )}
                  </AnimatePresence>
                </div>
              )}

              {/* Remember me */}
              {mode !== "reset" && (
                <div className="flex items-center justify-between pt-0.5">
                  <label className="group flex cursor-pointer items-center gap-2.5 select-none">
                    <input
                      type="checkbox"
                      checked={rememberMe}
                      disabled={isSubmitting || Boolean(verifiedRole)}
                      onChange={(e) => setRememberMe(e.target.checked)}
                      className="peer sr-only"
                    />
                    <span className="flex h-4 w-4 items-center justify-center rounded border border-white/20 bg-[#080d1a] transition-all peer-checked:border-violet-500 peer-checked:bg-violet-500 peer-focus-visible:ring-2 peer-focus-visible:ring-violet-400/50">
                      {rememberMe && (
                        <svg
                          viewBox="0 0 12 12"
                          fill="none"
                          className="h-3 w-3 text-white"
                          aria-hidden="true"
                        >
                          <path
                            d="M2.5 6.2L4.8 8.5L9.5 3.5"
                            stroke="currentColor"
                            strokeWidth="1.75"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          />
                        </svg>
                      )}
                    </span>
                    <span className="text-xs text-slate-400 transition-colors group-hover:text-slate-300">
                      Remember this device
                    </span>
                  </label>
                </div>
              )}

              {/* Submit button */}
              <motion.button
                type="submit"
                disabled={
                  isSubmitting ||
                  Boolean(verifiedRole) ||
                  !isFirebaseConfigured
                }
                whileHover={{ scale: isSubmitting ? 1 : 1.008 }}
                whileTap={{ scale: isSubmitting ? 1 : 0.988 }}
                className="group relative mt-2 flex w-full items-center justify-center gap-2 overflow-hidden rounded-xl bg-gradient-to-r from-violet-600 via-indigo-600 to-sky-600 px-4 py-3 text-sm font-medium text-white shadow-[0_8px_28px_-6px_rgba(124,58,237,0.55)] transition-all hover:shadow-[0_12px_32px_-6px_rgba(124,58,237,0.75)] focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-400 disabled:cursor-not-allowed disabled:opacity-60"
              >
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-0 -translate-x-full bg-gradient-to-r from-transparent via-white/15 to-transparent transition-transform duration-700 group-hover:translate-x-full"
                />
                {isSubmitting ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    <span>
                      {mode === "signin"
                        ? "Verifying credentials…"
                        : mode === "signup"
                          ? "Creating workspace…"
                          : "Sending reset link…"}
                    </span>
                  </>
                ) : verifiedRole ? (
                  <>
                    <CheckCircle2 className="h-4 w-4" />
                    <span>Authenticated</span>
                  </>
                ) : (
                  <>
                    <span>
                      {mode === "signin"
                        ? "Sign In"
                        : mode === "signup"
                          ? "Create Account"
                          : "Send Reset Link"}
                    </span>
                    <ArrowRight className="h-4 w-4 transition-transform duration-200 group-hover:translate-x-0.5" />
                  </>
                )}
              </motion.button>

              {mode === "reset" && (
                <button
                  type="button"
                  onClick={() => switchMode("signin")}
                  className="w-full pt-1 text-center text-xs font-medium text-slate-400 transition-colors hover:text-slate-200"
                >
                  ← Back to Sign In
                </button>
              )}
            </form>
          </>
        )}

        {/* Footer security note */}
        <div className="mt-7 border-t border-white/[0.06] pt-4 text-center text-[11px] text-slate-500">
          Role permissions are verified server-side upon authentication.
        </div>
      </motion.div>
    </section>
  );
}
