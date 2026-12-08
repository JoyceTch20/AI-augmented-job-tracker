"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import { api, ApiError, unwrap } from "@/lib/api/client";
import { useProviders } from "@/lib/api/hooks";
import { safeNextPath } from "@/lib/auth-paths";

export function AuthForm({ mode }: { mode: "login" | "register" }) {
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNextPath(params.get("next"));
  const callbackError = params.get("error");
  const deleted = params.get("deleted") === "1";
  const providers = useProviders();
  const [error, setError] = useState<string | null>(callbackError ? messageForCode(callbackError) : null);
  const [pending, setPending] = useState(false);
  const isRegister = mode === "register";

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setPending(true);
    const form = new FormData(event.currentTarget);
    const email = String(form.get("email") ?? "");
    const password = String(form.get("password") ?? "");
    try {
      if (isRegister) {
        const display_name = String(form.get("display_name") ?? "");
        unwrap(await api.POST("/api/v1/auth/register", { body: { email, password, display_name, locale: "fr" } }));
      } else {
        unwrap(await api.POST("/api/v1/auth/login", { body: { email, password } }));
      }
      router.replace(next);
    } catch (e) {
      setError(e instanceof ApiError ? messageFor(e) : "Something went wrong. Please try again.");
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <Card className="w-full max-w-sm">
        <h1 className="text-xl font-semibold">{isRegister ? "Create your account" : "Sign in to CareerPilot"}</h1>
        <form className="mt-6 space-y-4" onSubmit={onSubmit} noValidate={false}>
          {isRegister && (
            <div className="space-y-1">
              <Label htmlFor="display_name">Name</Label>
              <Input id="display_name" name="display_name" autoComplete="name" maxLength={200} />
            </div>
          )}
          <div className="space-y-1">
            <Label htmlFor="email">Email</Label>
            <Input id="email" name="email" type="email" autoComplete="email" required />
          </div>
          <div className="space-y-1">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              name="password"
              type="password"
              autoComplete={isRegister ? "new-password" : "current-password"}
              minLength={isRegister ? 12 : undefined}
              required
            />
            {isRegister && <p className="text-xs text-slate-500">At least 12 characters.</p>}
          </div>
          {deleted && !error && (
            <p role="status" className="rounded-md bg-emerald-50 p-2 text-sm text-emerald-800">
              Your account and all its data were deleted.
            </p>
          )}
          {error && (
            <p role="alert" className="rounded-md bg-red-50 p-2 text-sm text-red-700">
              {error}
            </p>
          )}
          <Button type="submit" className="w-full" disabled={pending}>
            {pending ? "Please wait…" : isRegister ? "Create account" : "Sign in"}
          </Button>
        </form>
        {providers.data?.includes("google") && (
          <>
            <div className="my-4 flex items-center gap-3 text-xs text-slate-400" aria-hidden>
              <span className="h-px flex-1 bg-slate-200" />or<span className="h-px flex-1 bg-slate-200" />
            </div>
            <a
              href={`/api/v1/auth/google/start?${new URLSearchParams({ next })}`}
              className="flex h-10 w-full items-center justify-center rounded-md border border-slate-300 bg-white text-sm font-medium hover:bg-slate-100"
            >
              Continue with Google
            </a>
          </>
        )}
        <p className="mt-4 text-center text-sm text-slate-600">
          {isRegister ? (
            <>Already have an account? <Link className="text-brand-700 underline" href="/login">Sign in</Link></>
          ) : (
            <>New here? <Link className="text-brand-700 underline" href="/register">Create an account</Link></>
          )}
        </p>
      </Card>
    </main>
  );
}

function messageFor(error: ApiError): string {
  return messageForCode(error.problem.code) ?? error.message;
}

/** Messages for API problem codes and for the error codes the Google callback redirects with. */
export function messageForCode(code: string): string {
  switch (code) {
    case "INVALID_CREDENTIALS":
      return "Email or password is incorrect.";
    case "EMAIL_TAKEN":
      return "An account already exists for this email.";
    case "REQUEST_INVALID":
      return "Please check the email address and use a password of at least 12 characters.";
    case "LOGIN_TEMPORARILY_LOCKED":
      return "Too many failed attempts. Please wait 15 minutes and try again.";
    case "TOO_MANY_REQUESTS":
      return "Too many attempts from your network. Please wait a few minutes.";
    case "ACCOUNT_EXISTS":
      return "An account already uses this email. Sign in with your password.";
    case "EMAIL_NOT_VERIFIED":
      return "Your Google email address is not verified.";
    case "OAUTH_DENIED":
      return "Google sign-in was cancelled.";
    case "SESSION_INVALID":
      return "Your session has ended. Please sign in again.";
    default:
      return "Sign-in did not work. Please try again.";
  }
}
