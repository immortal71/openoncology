import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/**
 * Middleware runs on the Edge runtime — Keycloak JS cannot run here.
 * Strategy: check for the presence of the "kc_token" sessionStorage key
 * by looking at a lightweight cookie "kc_auth" that the AuthProvider sets
 * on the client whenever it successfully authenticates.
 *
 * Protected routes that need authentication:
 *   /dashboard, /submit, /oncologist
 *
 * Protected routes that need the "oncologist" role:
 *   /oncologist
 *
 * Role enforcement is done server-side here by reading the cookie set by
 * the client-side AuthProvider. The real security boundary is the FastAPI
 * backend JWT check — this middleware is only for UX redirection.
 */

const PROTECTED = ["/dashboard", "/submit", "/oncologist"];
const ONCOLOGIST_ONLY = ["/oncologist"];

export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;

  const localDemo =
    process.env.NEXT_PUBLIC_ENABLE_DEMO_AUTH === "1" &&
    ["localhost", "127.0.0.1"].includes(request.nextUrl.hostname);
  if (localDemo) return NextResponse.next();

  // In invite-only deployments the submit page asks for the invite code itself and
  // the API rejects a missing or invalid token, so there is no Keycloak login to
  // redirect to. Every other protected route stays protected.
  if (process.env.NEXT_PUBLIC_AUTH_MODE === "invite" && pathname.startsWith("/submit")) {
    return NextResponse.next();
  }

  const isProtected = PROTECTED.some((path) => pathname.startsWith(path));
  if (!isProtected) return NextResponse.next();

  // Client sets "kc_auth=1" cookie after successful auth, "kc_role=oncologist" when applicable
  const isAuthed = request.cookies.get("kc_auth")?.value === "1";
  if (!isAuthed) {
    const loginUrl = request.nextUrl.clone();
    loginUrl.pathname = "/login";
    loginUrl.searchParams.set("next", pathname);
    return NextResponse.redirect(loginUrl);
  }

  const isOncologistRoute = ONCOLOGIST_ONLY.some((path) => pathname.startsWith(path));
  if (isOncologistRoute) {
    const role = request.cookies.get("kc_role")?.value ?? "";
    if (!role.includes("oncologist")) {
      const denied = request.nextUrl.clone();
      denied.pathname = "/";
      return NextResponse.redirect(denied);
    }
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/dashboard/:path*", "/submit/:path*", "/oncologist/:path*"],
};
