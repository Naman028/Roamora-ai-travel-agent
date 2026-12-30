import type {
  ChatErrorResponse,
  ChatResponse,
  DashboardPayload,
} from "@/features/chat/contracts/chat-contracts";
import type { ChatStep } from "@/features/chat/contracts/chat-stream";
import type { ModelVariant } from "@/features/model-selection/contracts/model-variant";

export type MessageStatus =
  | "pending"
  | "completed"
  | "failed"
  | "cancelled"
  /** More of this answer is still being checked. */
  | "arriving";

export interface ChatMessage {
  id: string;
  role: "assistant" | "user";
  content: string;
  kind: "onboarding" | "conversation";
  status: MessageStatus;
  requestId?: string;
  requestedModel?: ModelVariant;
  createdAt?: string;
  payload?: DashboardPayload;
  /** What the server is working on for this message. */
  step?: ChatStep;
  /** Set when the answer is stored in the account, so that it can be saved as a trip. */
  savedId?: string;
}

export type SavedReply = Required<Pick<ChatMessage, "content" | "payload" | "savedId" | "createdAt">>;

export interface ChatState {
  messages: ChatMessage[];
  submissionStatus:
    | "idle"
    | "submitting"
    | "completed"
    | "failed"
    | "cancelled";
  activeUserMessageId: string | null;
  error: ChatErrorResponse["error"] | null;
}

export interface ChatSuccess {
  data: ChatResponse;
  requestId: string;
}
