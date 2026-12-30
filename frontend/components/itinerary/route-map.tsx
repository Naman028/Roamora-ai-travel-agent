export type RouteStop = { label: string; detail: string };

const MAX_STOPS = 4;
const positions = [[17, 14], [31, 39], [19, 64], [35, 88]] as const;

/** A drawn route, not a real map: the order of the days is true, the positions are not. */
export function RouteMap({ stops }: { stops: RouteStop[] }) {
  const shown = stops.slice(0, MAX_STOPS);
  const line = shown.map((_, index) => {
    const [x, y] = positions[index];
    if (index === 0) return `M${x} ${y}`;
    const [fromX, fromY] = positions[index - 1];
    return `C${fromX} ${fromY + 14} ${x} ${y - 14} ${x} ${y}`;
  }).join(" ");
  return (
    <div className="route-map">
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 0H100V100H64C70 86 52 80 56 66S36 48 41 34 22 20 26 0Z" fill="#f4f1ec" />
        <path d="M26 0C22 20 45 20 41 34S60 52 56 66 70 86 64 100" fill="none" stroke="#fff" strokeWidth="5" vectorEffect="non-scaling-stroke" />
        <g fill="none" stroke="#e1dcd3" strokeWidth="1.4" vectorEffect="non-scaling-stroke">
          <path d="M34 8 100 22M45 30 100 44M58 60 100 52M60 74 100 82M62 0 78 100M88 0 84 60 100 96M50 40 74 0" />
        </g>
        <path d={line} fill="none" stroke="#0a8794" strokeWidth="2.4" strokeDasharray="5 5" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
      </svg>
      <ol aria-label="Route by day">
        {shown.map((stop, index) => (
          <li key={stop.detail} style={{ left: `${positions[index][0]}%`, top: `${positions[index][1]}%` }}>
            <span className="route-map__number" aria-hidden="true">{index + 1}</span>
            <span className="route-map__label"><strong>{stop.label}</strong> <span>{stop.detail}</span></span>
          </li>
        ))}
      </ol>
      <p>Sketch, not a map{stops.length > MAX_STOPS ? ` · +${stops.length - MAX_STOPS} more days` : ""}</p>
    </div>
  );
}
