import { z } from "zod";
import { PASSWORD_MAX, passwordRules } from "@/features/account/password";
import { accountAuth } from "@/server/account/auth";
import { accountBody, accountBoundary, AccountHttpError, assertSameOrigin, limitAttempts, privateHeaders } from "@/server/account/http";

const MAILS_PER_WINDOW = 3;
const requestSchema = z.object({ email: z.email().max(254) }).strict();
const resetSchema = z.object({ token: z.string().min(1).max(2048), password: z.string().max(PASSWORD_MAX) }).strict();
const isRefusal = (status = 0) => status >= 400 && status < 500 && status !== 429;
const done = () => new Response(null, { status: 204, headers: privateHeaders });

/** Sends the e-mail with the link. The answer is the same whether the address is registered or not. */
export async function POST(request: Request) {
  return accountBoundary(async () => {
    assertSameOrigin(request);
    const { email } = await accountBody(request, requestSchema);
    // Counted apart from sign-ins, so that nobody can lock a user out by asking for links.
    limitAttempts(`reset:${email}`, MAILS_PER_WINDOW);
    const { error } = await (await accountAuth()).auth.resetPasswordForEmail(email);
    if (error && !(error.status && error.status < 500)) throw new AccountHttpError(503, "ACCOUNT_UNAVAILABLE");
    // Supabase refuses too many mails only for registered addresses, so a refusal must not be visible.
    if (error) console.error("password_mail_refused", error.code ?? "unknown");
    return done();
  });
}

/** Sets the new password with the token of the link. Only this request uses the token up, so a mail scanner that opens the link does no harm. */
export async function PUT(request: Request) {
  return accountBoundary(async () => {
    assertSameOrigin(request);
    const { token, password } = await accountBody(request, resetSchema);
    if (passwordRules(password).some((rule) => !rule.met)) throw new AccountHttpError(422, "WEAK_PASSWORD");
    const { auth } = await accountAuth();
    const link = await auth.verifyOtp({ token_hash: token, type: "recovery" });
    if (link.error) throw isRefusal(link.error.status) ? new AccountHttpError(400, "LINK_INVALID") : new AccountHttpError(503, "ACCOUNT_UNAVAILABLE");
    const { error } = await auth.updateUser({ password });
    // Ends the session of the link and, after a change, every other one: someone else may know the old password.
    const ended = await auth.signOut({ scope: error ? "local" : "global" });
    if (ended.error) console.error("password_sign_out_failed", ended.error.code ?? "unknown");
    if (error) throw isRefusal(error.status) ? new AccountHttpError(409, "PASSWORD_REFUSED") : new AccountHttpError(503, "ACCOUNT_UNAVAILABLE");
    return done();
  });
}
