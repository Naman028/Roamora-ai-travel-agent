import { legsInputSchema, legsResultSchema } from "@/features/map/contracts";
import { placesRoute } from "@/server/places/backend";
export const POST = placesRoute("legs", legsInputSchema, legsResultSchema);
