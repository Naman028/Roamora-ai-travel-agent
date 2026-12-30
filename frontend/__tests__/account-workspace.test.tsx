import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "@/components/app-shell/app-shell";
import { AuthForm } from "@/features/account/auth-form";
import { chatTitle } from "@/features/account/use-account";

const replace = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace, refresh: vi.fn() }) }));
const id = "10000000-0000-4000-8000-000000000001";
const date = "2026-10-14T10:00:00Z";
const conversation = { id, title: "Berlin weekend", revision: 0, created_at: date, updated_at: date };

describe("account UI failure states", () => {
  beforeEach(() => { vi.restoreAllMocks(); replace.mockClear(); });

  it("does not enter a workspace after failed login or invent a session", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({}, { status: 400 }));
    render(<AuthForm />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "traveler@example.test" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong-password" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Email or password is not correct"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(replace).not.toHaveBeenCalled();
  });

  it("does not claim a sign-in while the account service is unavailable", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({}, { status: 503 }));
    render(<AppShell />);
    expect(await screen.findByRole("heading", { name: "Saved trips are not available" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "View all" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Menu" }));
    expect(within(screen.getByRole("dialog")).queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
  });

  function serve(answer: (body: { operation_id: string; model_variant: string; expected_revision: number; message: string }) => Response) {
    const sent: { url: string; body: string }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (init?.method === "POST" && typeof init.body === "string") {
        sent.push({ url, body: init.body });
        if (url.endsWith("/messages")) return answer(JSON.parse(init.body));
        if (url === "/api/account/trips") return Response.json({ id, title: conversation.title, version: 1, created_at: date, updated_at: date }, { status: 201 });
        return Response.json(conversation, { status: 201 });
      }
      if (url === `/api/account/conversations/${id}`) return Response.json({ ...conversation, revision: 4, messages: [
        { id: "10000000-0000-4000-8000-000000000002", role: "user", content: "Question from another tab", model_variant: "base", response: null, created_at: date }] });
      if (url === "/api/status") return Response.json({ online: true, model_choice: true });
      return Response.json({ items: [] });
    });
    return sent;
  }
  async function ask(text: string) {
    render(<AppShell />);
    await screen.findByRole("button", { name: "View all" });
    const box = screen.getByRole("textbox", { name: "Ask Roamora about your travel idea" });
    fireEvent.change(await screen.findByRole("combobox", { name: "Model" }), { target: { value: "base" } });
    fireEvent.change(box, { target: { value: text } });
    fireEvent.keyDown(box, { key: "Enter" });
  }
  const reply = (operation: { model_variant: string; message: string }) => Response.json({ conversation_revision: 1,
    user_message: { id: "10000000-0000-4000-8000-000000000003", role: "user", content: operation.message, model_variant: operation.model_variant, response: null, created_at: date },
    assistant_message: { id: "10000000-0000-4000-8000-000000000004", role: "assistant", content: "Two calm days.", model_variant: operation.model_variant, created_at: date, response: {
      session_id: "s", selected_model: operation.model_variant, adapter_loaded: false, parse_success: true, fallback_used: false, retry_used: false, assistant_message: "Two calm days.",
      dashboard_payload: { intent: "itinerary_generation", itinerary: [{ day: 1, activity: "Museum visit" }] } } } });

  it("saves a new chat in the account, and a manual retry repeats the same operation", async () => {
    let tries = 0;
    const sent = serve((operation) => { tries += 1; return tries === 1 ? Response.json({}, { status: 503 }) : reply(operation); });
    await ask("Plan Berlin for two days");
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Two calm days.")).toBeInTheDocument();
    expect(screen.getAllByText("Museum visit").length).toBeGreaterThan(0);
    expect(sent.map((item) => item.url)).toEqual(["/api/account/conversations", `/api/account/conversations/${id}/messages`, `/api/account/conversations/${id}/messages`]);
    expect(sent[2].body).toBe(sent[1].body);
    expect(sent[1].body).toContain('"model_variant":"base"');
    fireEvent.click(screen.getByRole("button", { name: "Save this trip" }));
    expect(await screen.findByRole("button", { name: "Saved to your trips" })).toBeDisabled();
  });

  it("loads the chat again after a change in another tab and keeps the typed message", async () => {
    serve(() => Response.json({ error: { code: "STATE_CONFLICT" } }, { status: 409 }));
    await ask("Plan Berlin for two days");
    expect(await screen.findByText("Question from another tab")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("changed in the meantime");
    expect(screen.getByRole("textbox", { name: "Ask Roamora about your travel idea" })).toHaveValue("Plan Berlin for two days");
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  it("removes private content when the sign-in ends", async () => {
    serve(() => Response.json({}, { status: 401 }));
    await ask("A private plan");
    expect(await screen.findByText(/You are signed out/)).toBeInTheDocument();
    expect(screen.queryByText("A private plan")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "View all" })).not.toBeInTheDocument();
  });

  it("makes a chat title from the first line without splitting characters", () => {
    expect(chatTitle("  Plan Rome\nwith details")).toBe("Plan Rome");
    expect(Array.from(chatTitle("🏝️".repeat(80)))).toHaveLength(60);
  });
});
