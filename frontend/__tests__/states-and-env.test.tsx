import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import ErrorPage from "@/app/error";
import { CurrentTripEmptyState } from "@/components/itinerary/current-trip-empty-state";
import { SavedTripsEmptyState } from "@/components/saved-trips/saved-trips-empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { backendEnvInputSchema } from "@/server/env/backend-env";

describe("truthful empty and error states", () => {
  it("leads to the workspace for planning", () => {
    render(<CurrentTripEmptyState />);
    expect(
      screen.getByRole("heading", { name: "No trip in motion yet" }),
    ).toBeVisible();
    expect(
      screen.getByRole("link", { name: "Open your workspace" }),
    ).toHaveAttribute("href", "/workspace");
  });

  it("says that chats on this page are not saved", () => {
    render(<SavedTripsEmptyState />);
    expect(screen.getByRole("heading", { name: "A fresh page" })).toBeVisible();
    expect(screen.getByText(/not saved/i)).toBeVisible();
  });

  it("offers a retry on the error page", () => {
    const retry = vi.fn();
    render(<ErrorPage retry={retry} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it("renders a safe error without exposing exception content", () => {
    render(
      <ErrorState
        title="A safe title"
        description="A safe explanation."
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("A safe title");
    expect(screen.getByRole("alert")).not.toHaveTextContent("stack");
  });
});

describe("environment schemas", () => {
  it("requires a valid backend URL and non-empty server secret", () => {
    expect(() =>
      backendEnvInputSchema.parse({
        BACKEND_API_URL: "not-a-url",
        BACKEND_API_KEY: "",
      }),
    ).toThrow();
    expect(() => backendEnvInputSchema.parse({})).toThrow();
  });
});
