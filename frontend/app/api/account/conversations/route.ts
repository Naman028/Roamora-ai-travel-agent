import { conversationListSchema, conversationSchema, titleInput } from "@/features/account/contracts";
import { accountRoute } from "@/server/account/backend";
export const GET = accountRoute("GET", "/account/conversations", null, conversationListSchema);
export const POST = accountRoute("POST", "/account/conversations", titleInput, conversationSchema);
