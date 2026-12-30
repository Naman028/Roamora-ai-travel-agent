import { accountAuth } from "@/server/account/auth";
import { privateHeaders } from "@/server/account/http";
import { z } from "zod";

export async function GET(request: Request) {
  const url = new URL(request.url);
  const token = z.string().min(1).max(2048).safeParse(url.searchParams.get("token_hash"));
  if (token.success && url.searchParams.get("type") === "email") {
    try {
      const result = await (await accountAuth()).auth.verifyOtp({ token_hash: token.data, type: "email" });
      if (!result.error) return new Response(null, { status: 303, headers: { ...privateHeaders, Location: "/", "Referrer-Policy": "no-referrer" } });
    } catch { /* The user receives a safe fixed redirect below. */ }
  }
  return new Response(null, { status: 303, headers: { ...privateHeaders, Location: "/login?link=used", "Referrer-Policy": "no-referrer" } });
}
