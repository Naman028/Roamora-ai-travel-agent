import { tripDetailSchema } from "@/features/account/contracts";
import { accountRoute, accountId } from "@/server/account/backend";
import { accountBoundary } from "@/server/account/http";
type Context = { params: Promise<{ id: string }> };
export async function GET(request: Request, context: Context) { return accountBoundary(async () => accountRoute("GET", `/account/trips/${await accountId(context.params)}`, null, tripDetailSchema)(request)); }
export async function DELETE(request: Request, context: Context) { return accountBoundary(async () => accountRoute("DELETE", `/account/trips/${await accountId(context.params)}`, null, null)(request)); }
