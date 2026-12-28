"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { DEMO_ID } from "@/lib/demo-data";
import { useAuth } from "@/components/providers/AuthProvider";

function LoginContent() {
  const { auth, login, isLoading } = useAuth();
  const [loginError, setLoginError] = useState("");
  const searchParams = useSearchParams();
  const next = searchParams.get("next") || "/dashboard";
  const authConfigured = Boolean(process.env.NEXT_PUBLIC_KEYCLOAK_URL);

  useEffect(() => {
    if (auth.authenticated && typeof window !== "undefined") {
      window.location.href = next;
    }
  }, [auth.authenticated, next]);

  return (
    <main className="min-h-screen bg-gray-50 flex items-center justify-center p-6">
      <div className="max-w-md w-full bg-white rounded-2xl shadow-sm border border-gray-200 p-8">
        <h1 className="text-2xl font-bold text-gray-900 mb-2">Sign in to OpenOncology</h1>
        <p className="text-sm text-gray-600 mb-6">
          {authConfigured
            ? "Continue with your OpenOncology account."
            : "Account sign-in is not available on this site. Invited reviewers can submit a case with their invite code, or you can explore the example case."}
        </p>

        {authConfigured ? (
          <Button
            className="w-full"
            onClick={() => login().catch((error: unknown) => {
              setLoginError(error instanceof Error ? error.message : "Sign-in is unavailable. Please try again later.");
            })}
            disabled={isLoading}
          >
            {isLoading ? "Checking session..." : "Continue with Keycloak"}
          </Button>
        ) : (
          <Link href={`/results/${DEMO_ID}`} className="block text-sm font-medium underline underline-offset-4">
            Explore the example case
          </Link>
        )}
        {loginError && <p role="alert" className="mt-3 text-sm text-red-700">{loginError}</p>}
      </div>
    </main>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<main className="min-h-screen flex items-center justify-center p-6"><p className="text-sm text-slate-500">Loading login...</p></main>}>
      <LoginContent />
    </Suspense>
  );
}
