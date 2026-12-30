import "server-only";
import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";
import { z } from "zod";

const configSchema = z.object({ url: z.url().refine((value) => { const url = new URL(value); return url.protocol === "https:" && !url.username && !url.password && !url.search && !url.hash && url.pathname === "/"; }), key: z.string().min(1) });

export async function accountAuth() {
  const config = configSchema.parse({ url: process.env.SUPABASE_URL, key: process.env.SUPABASE_PUBLISHABLE_KEY });
  const cookieStore = await cookies();
  return createServerClient(config.url, config.key, {
    global: { fetch: (input, init) => fetch(input, { ...init, signal: init?.signal ? AbortSignal.any([init.signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000) }) },
    cookieOptions: { httpOnly: true, sameSite: "lax", secure: process.env.NODE_ENV === "production", path: "/" },
    cookies: {
      getAll: () => cookieStore.getAll(),
      setAll: (values) => { for (const { name, value, options } of values) cookieStore.set(name, value, options); },
    },
  });
}

export async function verifiedAccountToken(): Promise<string | null> {
  const auth = await accountAuth();
  const { data, error } = await auth.auth.getUser();
  if (error) {
    if (error.name === "AuthSessionMissingError" || error.status === 400 || error.status === 401 || error.status === 403) return null;
    throw new Error("Account verification is unavailable.");
  }
  if (!data.user) return null;
  const session = await auth.auth.getSession();
  return session.error || session.data.session?.user.id !== data.user.id ? null : session.data.session.access_token;
}
