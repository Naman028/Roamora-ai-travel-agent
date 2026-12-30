import {
  CHAT_REQUEST_MAX_BYTES,
  chatRequestSchema,
  type ChatErrorResponse,
} from "@/features/chat/contracts/chat-contracts";
import {
  BackendChatError,
  backendChat,
} from "@/server/backend/chat-client";
import { relay } from "@/server/backend/relay";
import { STREAM_TYPE } from "@/features/chat/contracts/chat-stream";
import {
  BodyLimitError,
  readLimitedBody,
} from "@/server/backend/read-limited-body";
import { visitorId } from "@/server/backend/visitor";

export const runtime = "nodejs";
export const maxDuration = 130;

function responseHeaders(requestId: string, retryAfter?: string): HeadersInit {
  return {
    "Cache-Control": "no-store",
    "Content-Type": "application/json; charset=utf-8",
    "X-Request-ID": requestId,
    ...(retryAfter ? { "Retry-After": retryAfter } : {}),
  };
}

function errorResponse(
  status: number,
  requestId: string,
  code: string,
  message: string,
  retryable = false,
  fieldErrors: Array<{ field: string; message: string }> = [],
  retryAfter?: string,
): Response {
  const payload: ChatErrorResponse = {
    error: {
      code,
      message,
      requestId,
      retryable,
      fieldErrors,
    },
  };
  return new Response(JSON.stringify(payload), {
    status,
    headers: responseHeaders(requestId, retryAfter),
  });
}

function isJsonContentType(value: string | null): boolean {
  return (
    value !== null &&
    /^application\/json(?:\s*;\s*charset=[\w-]+)?$/i.test(value)
  );
}

function failureOf(error: unknown): { status: number } & Omit<ChatErrorResponse["error"], "requestId"> {
  return error instanceof BackendChatError
    ? { status: error.status, code: error.code, message: error.message, retryable: error.retryable, fieldErrors: error.fieldErrors }
    : { status: 500, code: "BFF_INTERNAL_ERROR", message: "The chat request could not be completed.", retryable: true, fieldErrors: [] };
}

export async function POST(request: Request): Promise<Response> {
  const requestId = crypto.randomUUID();

  if (!isJsonContentType(request.headers.get("Content-Type"))) {
    return errorResponse(
      415,
      requestId,
      "UNSUPPORTED_MEDIA_TYPE",
      "Chat requests must use application/json.",
    );
  }

  let requestText: string;
  try {
    requestText = await readLimitedBody(
      request.body,
      CHAT_REQUEST_MAX_BYTES,
      request.headers.get("Content-Length"),
    );
  } catch (error) {
    if (error instanceof BodyLimitError) {
      return errorResponse(
        413,
        requestId,
        "REQUEST_TOO_LARGE",
        "The chat request is too large.",
      );
    }
    return errorResponse(
      400,
      requestId,
      "INVALID_REQUEST_BODY",
      "The chat request body could not be read.",
    );
  }

  if (!requestText.trim()) {
    return errorResponse(
      400,
      requestId,
      "MISSING_REQUEST_BODY",
      "A JSON request body is required.",
    );
  }

  let requestPayload: unknown;
  try {
    requestPayload = JSON.parse(requestText);
  } catch {
    return errorResponse(
      400,
      requestId,
      "INVALID_JSON",
      "The chat request contains invalid JSON.",
    );
  }

  const parsedRequest = chatRequestSchema.safeParse(requestPayload);
  if (!parsedRequest.success) {
    const fieldErrors = parsedRequest.error.issues.map((issue) => ({
      field: issue.path.join(".") || "body",
      message: issue.message,
    }));
    return errorResponse(
      422,
      requestId,
      "VALIDATION_ERROR",
      "The chat request did not pass validation.",
      false,
      fieldErrors,
    );
  }

  const left = new AbortController();
  const events = backendChat(parsedRequest.data, requestId, AbortSignal.any([request.signal, left.signal]), visitorId(request));
  try {
    // Everything that can be refused is refused before the first part, so it still gets its own status.
    let next = await events.next();
    if (request.headers.get("Accept")?.includes(STREAM_TYPE) && !next.done && next.value.type !== "done") {
      const first = next.value;
      const all = async function* () { yield first; yield* events; };
      return relay(all(), responseHeaders(requestId), (error) => {
        const { status, ...value } = failureOf(error);
        return { type: "error", status, value: { ...value, requestId } };
      }, () => left.abort());
    }
    while (!next.done && next.value.type !== "done") next = await events.next();
    if (next.done) throw new Error("no_answer");
    return new Response(JSON.stringify(next.value.value), {
      status: 200,
      headers: responseHeaders(requestId),
    });
  } catch (error) {
    const { status, code, message, retryable, fieldErrors } = failureOf(error);
    return errorResponse(status, requestId, code, message, retryable, fieldErrors, error instanceof BackendChatError ? error.retryAfter : undefined);
  }
}
