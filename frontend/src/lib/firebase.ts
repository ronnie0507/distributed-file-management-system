export async function requestPasswordReset(email: string): Promise<void> {
  const response = await fetch("/api/auth/password/reset", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: email.trim() }),
  });
  if (!response.ok) throw new Error("Could not request a password reset. Try again later.");
}
