import { z } from "zod";
import { chatResponseSchema } from "@/features/chat/contracts/chat-contracts";
import { modelVariantSchema } from "@/features/model-selection/contracts/model-variant";

export const titleInput = z.object({ title: z.string().trim().min(1).max(120) }).strict();
export const messageInput = z.object({ message: z.string().trim().min(1).max(4000), model_variant: modelVariantSchema, operation_id: z.uuid(), expected_revision: z.number().int().min(0).max(1000) }).strict();
export const tripInput = titleInput.extend({ source_message_id: z.uuid() });
export const versionInput = z.object({ source_message_id: z.uuid(), expected_version: z.number().int().min(1).max(100) }).strict();
const timestamp = z.iso.datetime({ offset: true });
const common = { id: z.uuid(), title: z.string().min(1).max(120), created_at: timestamp, updated_at: timestamp };
export const conversationSchema = z.object({ ...common, revision: z.number().int().nonnegative() }).strict();
export const messageSchema = z.object({ id: z.uuid(), role: z.enum(["user", "assistant"]), content: z.string().max(512000), model_variant: modelVariantSchema, response: chatResponseSchema.nullable(), created_at: timestamp }).strict();
export const conversationDetailSchema = conversationSchema.extend({ messages: z.array(messageSchema).max(200) });
export const conversationListSchema = z.object({ items: z.array(conversationSchema).max(50) }).strict();
export const messageResultSchema = z.object({ conversation_revision: z.number().int().nonnegative(), user_message: messageSchema, assistant_message: messageSchema }).strict();
/** Shown in the menu. Kept with the sign-in account, not in the Roamora database. */
export const nameSchema = z.string().trim().min(1).max(80);
export const profileSchema = z.object({ name: nameSchema.nullable() }).strict();
export const tripSchema = z.object({ ...common, destination: z.string().nullish(), version: z.number().int().min(1).max(100) }).strict();
export const versionSchema = z.object({ id: z.uuid(), version: z.number().int().min(1).max(100), source_message_id: z.uuid(), snapshot: chatResponseSchema, created_at: timestamp }).strict();
export const tripDetailSchema = tripSchema.extend({ versions: z.array(versionSchema).max(100) });
export const tripListSchema = z.object({ items: z.array(tripSchema).max(50) }).strict();
export type MessageInput = z.infer<typeof messageInput>;
export type ConversationSummary = z.infer<typeof conversationSchema>;
export type TripSummary = z.infer<typeof tripSchema>;
export type Conversation = z.infer<typeof conversationDetailSchema>;
export type Trip = z.infer<typeof tripDetailSchema>;
