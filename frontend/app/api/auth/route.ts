import { z } from "zod";
import { accountAuth } from "@/server/account/auth";
import { accountBody, accountBoundary, AccountHttpError, assertSameOrigin, limitAttempts, privateHeaders } from "@/server/account/http";

const credentials = z.object({ action: z.enum(["login", "register"]), email: z.email().max(254), password: z.string().min(1).max(128) }).strict().refine((value) => value.action !== "register" || value.password.length >= 12);

export async function POST(request: Request) {
  return accountBoundary(async () => {
    assertSameOrigin(request);
    const input = await accountBody(request, credentials);
    limitAttempts(input.email);
    const auth = await accountAuth();
    const result = input.action === "register"
      ? await auth.auth.signUp({ email: input.email, password: input.password })
      : await auth.auth.signInWithPassword({ email: input.email, password: input.password });
    if (result.error) {
      const status = result.error.status ?? 0;
      throw status >= 400 && status < 500 && status !== 429 ? new AccountHttpError(400, "AUTH_FAILED") : new AccountHttpError(503, "ACCOUNT_UNAVAILABLE");
    }
    return Response.json({ confirmation_required: !result.data.session }, { headers: privateHeaders });
  });
}

export async function DELETE(request: Request) {
  return accountBoundary(async () => {
    assertSameOrigin(request);
    const result = await (await accountAuth()).auth.signOut();
    if (result.error) throw new AccountHttpError(503, "SIGN_OUT_FAILED");
    return new Response(null, { status: 204, headers: privateHeaders });
  });
}
