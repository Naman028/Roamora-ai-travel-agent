import { suggestionListSchema } from "@/features/planner/contracts";
import { accountRoute, accountId } from "@/server/account/backend";
import { accountBoundary } from "@/server/account/http";
export async function GET(request: Request, context: { params: Promise<{ id: string; stopId: string }> }) {
  return accountBoundary(async () => {
    const stopId = await accountId(context.params.then((params) => ({ id: params.stopId })));
    return accountRoute("GET", `/account/plans/${await accountId(context.params)}/stops/${stopId}/alternatives`, null, suggestionListSchema)(request);
  });
}
