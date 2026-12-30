import { hotelInputSchema, hotelResultSchema } from "@/features/map/contracts";
import { placesRoute } from "@/server/places/backend";
export const POST = placesRoute("hotels", hotelInputSchema, hotelResultSchema);
