import { locateInputSchema, locateResultSchema } from "@/features/map/contracts";
import { placesRoute } from "@/server/places/backend";
export const POST = placesRoute("locate", locateInputSchema, locateResultSchema);
