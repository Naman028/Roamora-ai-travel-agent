import { tripListSchema, tripSchema, tripInput } from "@/features/account/contracts";
import { accountRoute } from "@/server/account/backend";
export const GET = accountRoute("GET", "/account/trips", null, tripListSchema);
export const POST = accountRoute("POST", "/account/trips", tripInput, tripSchema);
