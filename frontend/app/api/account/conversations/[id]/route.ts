import { conversationDetailSchema } from "@/features/account/contracts";
import { accountRoute, accountId } from "@/server/account/backend";
import { accountBoundary } from "@/server/account/http";
type Context = { params: Promise<{ id: string }> };
export async function GET(request: Request, context: Context) { return accountBoundary(async () => accountRoute("GET", `/account/conversations/${await accountId(context.params)}`, null, conversationDetailSchema)(request)); }
export async function DELETE(request: Request, context: Context) { return accountBoundary(async () => accountRoute("DELETE", `/account/conversations/${await accountId(context.params)}`, null, null)(request)); }
