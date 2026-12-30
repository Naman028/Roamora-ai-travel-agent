import { z } from "zod";

const link = z.string().max(500).regex(/^https:\/\//);

/** One published fact, as shown beside a plan and in the chat. */
export const factCardSchema = z.object({
  topic: z.enum(["currency", "electricity", "tipping", "languages", "emergency", "timezone"]), text: z.string().min(1).max(600), source: z.string().min(1).max(200), url: link, checked_on: z.iso.date(),
}).strict();
