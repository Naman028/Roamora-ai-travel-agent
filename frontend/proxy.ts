import { NextResponse, type NextRequest } from "next/server";

/** The Content Security Policy. Next.js puts the nonce on its own scripts, so a script that somebody smuggles into a page does not run. */
export function proxy(request: NextRequest) {
  const nonce = btoa(crypto.randomUUID());
  const policy = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${process.env.NODE_ENV === "development" ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob: https://tile.openstreetmap.org https://upload.wikimedia.org https://thumb.wikimedia.org",
    "font-src 'self'",
    "connect-src 'self' https://en.wikipedia.org",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "worker-src 'self' blob:",
  ].join("; ");
  const headers = new Headers(request.headers);
  headers.set("Content-Security-Policy", policy);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", policy);
  return response;
}

// Not for API answers and files: they contain no page.
export const config = { matcher: "/((?!api/|_next/static|.*\\.(?:webp|png|svg|ico)$).*)" };
