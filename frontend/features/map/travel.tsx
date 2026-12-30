import { Bike, CarTaxiFront, Footprints, TrainFront, type LucideIcon } from "lucide-react";
import type { Travel, TravelMode } from "./contracts";

export const travelModes: Record<TravelMode, { label: string; Icon: LucideIcon; google: string }> = {
  walk: { label: "Walk", Icon: Footprints, google: "walking" },
  bike: { label: "Bike", Icon: Bike, google: "bicycling" },
  transit: { label: "Public transport", Icon: TrainFront, google: "transit" },
  car: { label: "Taxi or car", Icon: CarTaxiFront, google: "driving" },
};
export const kilometres = (metres: number) => metres < 950 ? `${Math.round(metres / 50) * 50} m` : `${(metres / 1000).toFixed(1)} km`;
export const minutesOf = (way: Travel) => way.options.find((option) => option.mode === way.mode)?.minutes ?? 0;

/** Every way to get to the next place, the one the plan reckons with first. All numbers are estimates. */
export function TravelLine({ way }: { way: Travel }) {
  const options = way.options.toSorted((first, second) => Number(second.mode === way.mode) - Number(first.mode === way.mode));
  return <span className="travel-line">
    {options.map(({ mode, minutes }, index) => {
      const { label, Icon } = travelModes[mode];
      return <span key={mode} className={index === 0 ? "travel-line__main" : undefined} title={label}>
        <Icon size={15} aria-hidden="true" /><span className={index === 0 ? undefined : "visually-hidden"}>{label}</span> {minutes} min
      </span>;
    })}
    <span>{kilometres(way.distance_meters)}</span>
  </span>;
}
