import { Bookmark } from "lucide-react";
import { EmptyState } from "@/components/ui/empty-state";
import type { SavedTripsState } from "@/lib/domain/models";

const savedTrips: SavedTripsState = { kind: "empty", trips: [] };

export function SavedTripsEmptyState() {
  return (
    <EmptyState
      icon={<Bookmark size={22} />}
      title="A fresh page"
      description={
        savedTrips.trips.length === 0
          ? "Chats on this page are not saved. Saved trips are in your workspace."
          : "Your saved plans will appear here."
      }
    />
  );
}
