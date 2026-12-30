import { messageInput, messageResultSchema } from "@/features/account/contracts";
import { accountRoute, accountId } from "@/server/account/backend";
import { accountBoundary } from "@/server/account/http";
export async function POST(request: Request, context: { params: Promise<{ id: string }> }) { return accountBoundary(async () => accountRoute("POST", `/account/conversations/${await accountId(context.params)}/messages`, messageInput, messageResultSchema)(request)); }
