import { planDetailSchema, planInputSchema, planListSchema } from "@/features/planner/contracts";
import { accountRoute } from "@/server/account/backend";
export const GET = accountRoute("GET", "/account/plans", null, planListSchema);
export const POST = accountRoute("POST", "/account/plans", planInputSchema, planDetailSchema);
