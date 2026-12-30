import { TravelLine } from "@/features/map/travel";
import { restSchema, type Notice, type PlanDetail } from "./contracts";
import { AddStop } from "./add-stop";
import { dayDate, NOT_KNOWN, restLabels } from "./format";
import { Notices, SampleLabel, SourceLine } from "./place-info";
import { StopCard } from "./stop-card";
import type { PlannerState } from "./use-planner";

export function DayCard({ index, plan, notices, used, planner }: { index: number; plan: PlanDetail; notices: Notice[]; used: Set<string>; planner: PlannerState }) {
  const day = plan.itinerary.days[index];
  const { weather } = day;
  const back = plan.legs.find((leg) => leg.day === index && leg.to_stop === null);
  const ids = new Set(day.stops.map((stop) => stop.id));
  return <section className="planner-day" id={`plan-day-${index + 1}`} aria-labelledby={`plan-day-${index + 1}-title`}>
    <h4 id={`plan-day-${index + 1}-title`}>Day {index + 1} <span>{dayDate(day.date)}</span></h4>
    {weather ? <div className="planner-weather">
      <p><strong>{weather.low}° to {weather.high}°</strong> · {weather.summary} · Chance of rain: {weather.rain_chance === null ? NOT_KNOWN : `${weather.rain_chance}%`} <SampleLabel source={weather.source} /></p>
      {weather.source.origin !== "simulated" && <><p className="planner-fine">Forecast, it can change.</p><SourceLine source={weather.source} /></>}
    </div> : <p className="planner-weather">Weather: {NOT_KNOWN}</p>}
    <div className="planner-rest" role="group" aria-label={`Rest on day ${index + 1}`}>
      {restSchema.options.map((rest) => <button key={rest} id={`day-${index}-${rest}`} type="button" aria-pressed={day.rest === rest} aria-disabled={planner.busy || undefined}
        onClick={() => { if (day.rest !== rest) void planner.change({ op: "set_rest", day: index, rest }); }}>{restLabels[rest]}</button>)}
    </div>
    <Notices notices={notices.filter((notice) => notice.day === index && !(notice.code === "weather_unknown" && !weather) && (notice.stop_id === null || !ids.has(notice.stop_id)))} label={`Notes about day ${index + 1}`} />
    {day.stops.length === 0 && <p className="planner-soft">{day.rest === "full" ? "Nothing planned. Enjoy the rest." : "No stops yet."}</p>}
    <ol className="planner-stops">{day.stops.map((stop, position) => <StopCard key={stop.id} stop={stop} day={index} position={position} plan={plan} planner={planner}
      notices={notices.filter((notice) => notice.stop_id === stop.id)} />)}</ol>
    {back && <p className="planner-travel"><span className="planner-fine">Back to your hotel</span><TravelLine way={back} /></p>}
    <AddStop day={index} info={day} places={planner.places} used={used} busy={planner.busy} onAdd={planner.change} onLoadPlaces={() => void planner.loadPlaces()} />
  </section>;
}
