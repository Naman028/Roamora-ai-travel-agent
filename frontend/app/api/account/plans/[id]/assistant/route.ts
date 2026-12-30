import { assistantInputSchema, assistantReplySchema } from "@/features/planner/contracts";
import { accountRoute, accountId } from "@/server/account/backend";
import { accountBoundary } from "@/server/account/http";
export async function POST(request: Request, context: { params: Promise<{ id: string }> }) { return accountBoundary(async () => accountRoute("POST", `/account/plans/${await accountId(context.params)}/assistant`, assistantInputSchema, assistantReplySchema)(request)); }
