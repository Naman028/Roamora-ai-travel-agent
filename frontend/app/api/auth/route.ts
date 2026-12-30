import { z } from "zod";
import { accountAuth } from "@/server/account/auth";
import { nameSchema } from "@/features/account/contracts";
import { PASSWORD_MAX, passwordRules } from "@/features/account/password";
import { accountBody, accountBoundary, AccountHttpError, assertSameOrigin, limitAttempts, privateHeaders } from "@/server/account/http";

const email = z.email().max(254);
const credentials = z.discriminatedUnion("action", [
  z.object({ action: z.literal("login"), email, password: z.string().min(1).max(PASSWORD_MAX) }).strict(),
  z.object({ action: z.literal("register"), name: nameSchema, email, password: z.string().max(PASSWORD_MAX) }).strict(),
]);

/** The name of the signed-in user. The user can change it at any time, so it is only ever text to show. */
export async function GET() {
  return accountBoundary(async () => {
    const { data } = await (await accountAuth()).auth.getUser();
    if (!data.user) throw new AccountHttpError(401, "AUTH_REQUIRED");
    return Response.json({ name: nameSchema.safeParse(data.user.user_metadata.name).data ?? null }, { headers: privateHeaders });
  });
}

export async function POST(request: Request) {
  return accountBoundary(async () => {
    assertSameOrigin(request);
    const input = await accountBody(request, credentials);
    if (input.action === "register" && passwordRules(input.password, input).some((rule) => !rule.met)) throw new AccountHttpError(422, "WEAK_PASSWORD");
    limitAttempts(input.email);
    const auth = await accountAuth();
    const result = input.action === "register"
      ? await auth.auth.signUp({ email: input.email, password: input.password, options: { data: { name: input.name } } })
      : await auth.auth.signInWithPassword({ email: input.email, password: input.password });
    if (result.error) {
      // Supabase can also refuse passwords known from data leaks.
      if (input.action === "register" && result.error.code === "weak_password") throw new AccountHttpError(422, "WEAK_PASSWORD");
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
