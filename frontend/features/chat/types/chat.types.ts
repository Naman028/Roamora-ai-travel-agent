import type {
  ChatErrorResponse,
  ChatResponse,
} from "@/features/chat/contracts/chat-contracts";
import type { ModelVariant } from "@/features/model-selection/contracts/model-variant";

export type MessageStatus =
  | "pending"
  | "completed"
  | "failed"
  | "cancelled";

export interface ChatMessage {
  id: string;
  role: "assistant" | "user";
  content: string;
  kind: "onboarding" | "conversation";
  status: MessageStatus;
  requestId?: string;
  requestedModel?: ModelVariant;
}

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
