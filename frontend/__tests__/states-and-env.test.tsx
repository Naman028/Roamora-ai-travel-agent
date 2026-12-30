import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import ErrorPage from "@/app/error";
import { CurrentTripCard } from "@/components/itinerary/current-trip-card";
import { ErrorState } from "@/components/ui/error-state";
import { backendEnvInputSchema } from "@/server/env/backend-env";

const noPins = { pins: [], legs: [], hotel: null, searching: false, missing: [] };

describe("truthful empty and error states", () => {
  it("shows no trip and leads to sign-in before anything is planned", () => {
    render(<CurrentTripCard trip={null} map={noPins} onOpenMap={vi.fn()} signedIn={false} onOpenPlan={vi.fn()} onNewPlan={vi.fn()} />);
    expect(screen.getByRole("heading", { name: "No trip in motion yet" })).toBeVisible();
    expect(screen.getByRole("link", { name: "Sign in to plan day by day" })).toHaveAttribute("href", "/login");
  });

  it("marks a trip from the chat as a draft and shows its route by day", () => {
    render(<CurrentTripCard signedIn map={noPins} onOpenMap={vi.fn()} trip={{ kind: "draft", payload: { intent: "itinerary_generation", trip_summary: { destination: "Porto", duration_days: 2 },
      itinerary: [{ day: 1, activity: "Riverside walk" }, { day: 1, activity: "Dinner" }, { day: 2, activity: "Museum" }] } }} onOpenPlan={vi.fn()} onNewPlan={vi.fn()} />);
    expect(screen.getByText("Draft")).toBeVisible();
    const stops = screen.getByRole("list", { name: "Route by day" });
    expect(stops).toHaveTextContent("Riverside walk Day 1");
    expect(stops).toHaveTextContent("Museum Day 2");
    expect(stops).not.toHaveTextContent("Dinner");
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
