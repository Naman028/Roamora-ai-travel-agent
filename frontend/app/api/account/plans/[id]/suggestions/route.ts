import { suggestionListSchema } from "@/features/planner/contracts";
import { accountRoute, accountId } from "@/server/account/backend";
import { accountBoundary } from "@/server/account/http";
export async function GET(request: Request, context: { params: Promise<{ id: string }> }) { return accountBoundary(async () => accountRoute("GET", `/account/plans/${await accountId(context.params)}/suggestions`, null, suggestionListSchema)(request)); }
