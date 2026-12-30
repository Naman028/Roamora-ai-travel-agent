import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthForm } from "@/features/account/auth-form";
import { Workspace } from "@/features/account/workspace";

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
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("could not be completed"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(replace).not.toHaveBeenCalled();
  });

  it("does not display authenticated controls before verification or when account configuration is unavailable", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({}, { status: 503 }));
    render(<Workspace />);
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create conversation" })).not.toBeInTheDocument();
    await screen.findByRole("button", { name: "Retry loading workspace" });
    expect(screen.getByText(/identity and saved workspace have not been verified/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create conversation" })).not.toBeInTheDocument();
  });

  it("never retries generation automatically and manual retry retains original operation and model", async () => {
    const bodies: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/messages")) {
        if (typeof init?.body === "string") bodies.push(init.body);
        return Response.json({}, { status: 503 });
      }
      if (url === "/api/account/conversations") return Response.json({ items: [conversation] });
      if (url === `/api/account/conversations/${id}`) return Response.json({ ...conversation, messages: [] });
      return Response.json({ items: [] });
    });
    render(<Workspace />);
    fireEvent.click(await screen.findByRole("button", { name: "Berlin weekend" }));
    await screen.findByRole("textbox", { name: "Travel request" });
    fireEvent.change(screen.getByLabelText("Model"), { target: { value: "base" } });
    fireEvent.change(screen.getByLabelText("Travel request"), { target: { value: "Plan Berlin for two days" } });
    fireEvent.click(screen.getByRole("button", { name: "Generate and save draft" }));
    const retry = await screen.findByRole("button", { name: "Retry original operation" });
    expect(bodies).toHaveLength(1);
    expect(screen.getByLabelText("Model")).toBeDisabled();
    fireEvent.click(retry);
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toBe(bodies[0]);
    expect(bodies[0]).toContain('"model_variant":"base"');
    expect(screen.getByRole("status")).not.toHaveTextContent("Draft generated");
  });
});
