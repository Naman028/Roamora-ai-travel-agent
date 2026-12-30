import { MapPinned } from "lucide-react";
import { ButtonLink } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { RouteTimeline } from "@/components/itinerary/route-timeline";
import type { EmptyTripState } from "@/lib/domain/models";

const emptyTrip: EmptyTripState = {
  kind: "empty",
  title: "No trip in motion yet",
  description:
    "Plan day by day in your workspace. You need an account for it.",
};

export function CurrentTripEmptyState() {
  return (
    <div className="trip-empty">
      <RouteTimeline />
      <EmptyState
        icon={<MapPinned size={22} />}
        title={emptyTrip.title}
        description={emptyTrip.description}
        action={
          <ButtonLink href="/workspace" variant="secondary">
            Open your workspace
          </ButtonLink>
        }
      />
    </div>
  );
}
