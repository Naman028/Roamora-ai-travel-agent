import { planDetailSchema } from "@/features/planner/contracts";
import { accountRoute, accountId } from "@/server/account/backend";
import { accountBoundary } from "@/server/account/http";
type Context = { params: Promise<{ id: string }> };
export async function GET(request: Request, context: Context) { return accountBoundary(async () => accountRoute("GET", `/account/plans/${await accountId(context.params)}`, null, planDetailSchema)(request)); }
export async function DELETE(request: Request, context: Context) { return accountBoundary(async () => accountRoute("DELETE", `/account/plans/${await accountId(context.params)}`, null, null)(request)); }
