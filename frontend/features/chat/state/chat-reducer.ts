import type {
  ChatMessage,
  ChatState,
} from "@/features/chat/types/chat.types";
import type { ChatStep } from "@/features/chat/contracts/chat-stream";
import type { ChatErrorResponse } from "@/features/chat/contracts/chat-contracts";

const onboardingMessage: ChatMessage = {
  id: "roamora-onboarding",
  role: "assistant",
  kind: "onboarding",
  content:
    "Welcome to Roamora. I’ll help turn the way you like to travel into a clear, considered plan.",
  status: "completed",
};

export const initialChatState: ChatState = {
  messages: [onboardingMessage],
  submissionStatus: "idle",
  activeUserMessageId: null,
  error: null,
};

type ChatAction =
  | { type: "submit"; message: ChatMessage }
  | { type: "retry"; userMessageId: string }
  | { type: "progress"; userMessageId: string; step: ChatStep }
  /** `assistantMessage` holds everything checked so far and replaces the part before it. */
  | { type: "part"; userMessageId: string; assistantMessage: ChatMessage }
  | {
      type: "succeed";
      userMessageId: string;
      assistantMessage: ChatMessage;
    }
  | {
      type: "fail";
      userMessageId: string;
      error: ChatErrorResponse["error"];
    }
  | { type: "cancel"; userMessageId: string }
  | { type: "load"; messages: ChatMessage[] }
  | { type: "reset" }
  | { type: "dismiss-error" };

/** An answer that was cut off is not kept: nobody could tell what is missing. */
const whole = (messages: ChatMessage[]) => messages.filter((message) => message.status !== "arriving");

function updateMessage(
  messages: ChatMessage[],
  id: string,
  update: Partial<ChatMessage>,
): ChatMessage[] {
  return messages.map((message) =>
    message.id === id ? { ...message, ...update } : message,
  );
}

export function chatReducer(
  state: ChatState,
  action: ChatAction,
): ChatState {
  switch (action.type) {
    case "submit":
      if (state.submissionStatus === "submitting") {
        return state;
      }
      return {
        messages: [...state.messages, action.message],
        submissionStatus: "submitting",
        activeUserMessageId: action.message.id,
        error: null,
      };
    case "retry":
      if (state.submissionStatus === "submitting") {
        return state;
      }
      return {
        ...state,
        messages: updateMessage(state.messages, action.userMessageId, {
          status: "pending",
          step: undefined,
        }),
        submissionStatus: "submitting",
        activeUserMessageId: action.userMessageId,
        error: null,
      };
    case "progress":
      return state.activeUserMessageId === action.userMessageId
        ? { ...state, messages: updateMessage(state.messages, action.userMessageId, { step: action.step }) } : state;
    case "part":
      // A late part of a chat that was closed or cancelled changes nothing.
      return state.activeUserMessageId === action.userMessageId
        ? { ...state, messages: [...whole(state.messages), action.assistantMessage] } : state;
    case "succeed":
      return {
        messages: [
          ...updateMessage(whole(state.messages), action.userMessageId, {
            status: "completed",
          }),
          action.assistantMessage,
        ],
        submissionStatus: "completed",
        activeUserMessageId: null,
        error: null,
      };
    case "fail":
      return {
        ...state,
        messages: updateMessage(whole(state.messages), action.userMessageId, {
          status: "failed",
          requestId: action.error.requestId,
        }),
        submissionStatus: "failed",
        activeUserMessageId: null,
        error: action.error,
      };
    case "cancel":
      return {
        ...state,
        messages: updateMessage(whole(state.messages), action.userMessageId, {
          status: "cancelled",
        }),
        submissionStatus: "cancelled",
        activeUserMessageId: null,
        error: null,
      };
    case "load":
      return { ...initialChatState, messages: action.messages };
    case "reset":
      return initialChatState;
    case "dismiss-error":
      return { ...state, error: null };
  }
}
