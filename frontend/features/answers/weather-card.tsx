import { Cloud, CloudFog, CloudLightning, CloudRain, CloudSun, Droplets, Shirt, Snowflake, Sun, Wind, type LucideIcon } from "lucide-react";
import type { Block } from "./blocks";
import type { LabelKey, Words } from "./labels";
import { OutLink } from "./text";

const looks: [RegExp, LucideIcon][] = [[/snow|sleet/i, Snowflake], [/thunder/i, CloudLightning], [/rain|drizzle|shower/i, CloudRain], [/mist|fog|haze|smoke/i, CloudFog], [/clear|sun/i, Sun], [/few|scattered/i, CloudSun]];
function Look({ summary, size }: { summary: string; size: number }) {
  const Icon = looks.find(([words]) => words.test(summary))?.[1] ?? Cloud;
  return <Icon size={size} strokeWidth={1.6} aria-hidden="true" />;
}

/** A simple rule from the temperature and rain above, not a forecast of its own. */
export function clothes({ temperature, summary, days }: Pick<Block<"weather">, "temperature" | "summary" | "days">): LabelKey[] {
  const highs = [...(temperature === null ? [] : [temperature]), ...days.map((day) => day.high)];
  if (highs.length === 0) return [];
  const warmest = Math.max(...highs);
  const wet = /rain|drizzle|shower/i.test(summary) || days.some((day) => (day.rain_chance ?? 0) >= 50 && !/snow/i.test(day.summary));
  return [warmest < 6 ? "wear_cold" : warmest < 16 ? "wear_cool" : warmest < 25 ? "wear_mild" : "wear_hot", ...(wet ? ["wear_rain" as const] : [])];
}

export function WeatherCard({ place, temperature, summary, humidity, wind, days, words: { say, number, date } }: Block<"weather"> & { words: Words }) {
  return <section className="answer__box" aria-label={`${say(temperature === null ? "next_days" : "weather_now")}: ${place}`}>
    <div className="weather-now">
      <Look summary={summary} size={52} />
      <div>
        <h2>{place}</h2>
        {temperature !== null ? <p className="answer__soft">{say("weather_now")}{summary ? ` · ${summary}` : ""}</p> : null}
      </div>
      {temperature !== null ? <strong className="weather-now__value">{number(temperature, "celsius")}</strong> : null}
    </div>
    {humidity !== null || wind !== null ? <ul className="answer__line">
      {humidity !== null ? <li><Droplets size={16} aria-hidden="true" />{say("humidity")} {number(humidity, "percent")}</li> : null}
      {wind !== null ? <li><Wind size={16} aria-hidden="true" />{say("wind")} {number(wind, "kilometer-per-hour")}</li> : null}
    </ul> : null}
    {days.length > 0 ? <>
      <h3>{say("next_days")}</h3>
      <ol className="weather-days">{days.map((day) => <li key={day.date}>
        <span>{date(day.date)}</span>
        <span className="weather-days__look"><Look summary={day.summary} size={20} /><span>{day.summary}</span></span>
        <span className="weather-days__rain">{day.rain_chance !== null ? <><Droplets size={14} aria-hidden="true" /><span className="visually-hidden">{say("rain")} </span>{number(day.rain_chance, "percent")}</> : null}</span>
        <strong>{day.low}° / {day.high}°</strong>
      </li>)}</ol>
    </> : null}
    <p className="answer__tip"><Shirt size={16} aria-hidden="true" />{clothes({ temperature, summary, days }).map((key) => say(key)).join(" ")}</p>
    <p className="answer__fine">{say("source")}: <OutLink href="https://openweathermap.org/" newTab={say("new_tab")}>OpenWeather</OutLink></p>
  </section>;
}
