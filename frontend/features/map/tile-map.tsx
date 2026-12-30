"use client";
import { BedDouble, Minus, Plus } from "lucide-react";
import Image from "next/image";
import { useEffect, useRef, useState, type PointerEvent } from "react";
import { HOTEL, type TripMapData } from "./contracts";
import { fit, labelSides, MAX_ZOOM, project, visibleTiles } from "./projection";
import { travelModes } from "./travel";
import "./map.css";

// shortcut: the free OpenStreetMap server gives no guarantee; move to an own or paid tile server when the app has many visitors.
const tileUrl = (zoom: number, x: number, y: number) => `https://tile.openstreetmap.org/${zoom}/${((x % 2 ** zoom) + 2 ** zoom) % 2 ** zoom}/${y}.png`;

const SHORTEST_BADGE = 84; // pixels between two places, below which their pins would touch the travel sign

/** A real map with one numbered pin per place. The same places are always listed as text next to it. */
export function TileMap({ map: { pins, legs, hotel }, label }: { map: TripMapData; label: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [zoomStep, setZoomStep] = useState(0);
  const [moved, setMoved] = useState({ x: 0, y: 0 });
  const drag = useRef<{ x: number; y: number } | null>(null);
  useEffect(() => {
    if (!box.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setSize({ width: entry.contentRect.width, height: entry.contentRect.height }));
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);

  const { width, height } = size;
  const start = fit(hotel ? [...pins, hotel.position] : pins, Math.max(60, width - 80), Math.max(60, height - 90));
  const zoom = Math.max(1, Math.min(MAX_ZOOM, start.zoom + zoomStep));
  const center = { x: start.center.x - moved.x, y: start.center.y - moved.y };
  const place = (position: { latitude: number; longitude: number }) => { const at = project(position, zoom); return { x: at.x - center.x * 2 ** zoom, y: at.y - center.y * 2 ** zoom }; };
  const points = pins.map(place);
  const stay = hotel ? place(hotel.position) : null;
  const pointOf = (id: string) => id === HOTEL ? stay : points[pins.findIndex((pin) => pin.id === id)];
  // Until the ways are known, the places of a day are simply joined.
  const lines = legs.length > 0 ? legs : pins.flatMap((pin, index) => pins[index + 1]?.day === pin.day ? [{ day: pin.day, from: pin.id, to: pins[index + 1].id, mode: null }] : []);
  const ways = lines.flatMap(({ day, from, to, mode }) => {
    const a = pointOf(from), b = pointOf(to);
    return a && b ? [{ key: `${day}-${from}-${to}`, day, a, b, mode: Math.hypot(a.x - b.x, a.y - b.y) >= SHORTEST_BADGE ? mode : null, middle: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } }] : [];
  });
  const signs = ways.flatMap((way) => way.mode ? [{ ...way, Icon: travelModes[way.mode].Icon }] : []);
  const sides = labelSides(points, width, [...signs.map((sign) => sign.middle), ...(stay ? [stay] : [])]);

  function move(event: PointerEvent) {
    if (!drag.current) return;
    const scale = 2 ** zoom;
    const step = { x: (event.clientX - drag.current.x) / scale, y: (event.clientY - drag.current.y) / scale };
    drag.current = { x: event.clientX, y: event.clientY };
    setMoved((current) => ({ x: current.x + step.x, y: current.y + step.y }));
  }

  return <div className="tile-map">
    <div ref={box} className="tile-map__view" role="img" aria-label={label}
      onPointerDown={(event) => { drag.current = { x: event.clientX, y: event.clientY }; event.currentTarget.setPointerCapture(event.pointerId); }}
      onPointerMove={move} onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }}>
      {width > 0 && <div className="tile-map__middle">
        {visibleTiles(center, zoom, width, height).map((tile) => <Image key={`${zoom}/${tile.x}/${tile.y}`} src={tileUrl(zoom, tile.x, tile.y)} alt="" width={256} height={256} unoptimized loading="eager" draggable={false}
          style={{ left: tile.left, top: tile.top }} />)}
        <svg className="tile-map__route">{ways.map(({ key, day, a, b }) => <line key={key} data-day={(day - 1) % 4} x1={a.x} y1={a.y} x2={b.x} y2={b.y} />)}</svg>
        {signs.map(({ key, day, middle, Icon }) => <span key={key} className="tile-map__way" data-day={(day - 1) % 4} style={{ left: middle.x, top: middle.y }}><Icon size={14} /></span>)}
        {stay && <span className="tile-map__pin tile-map__pin--hotel" style={{ left: stay.x, top: stay.y }}><b><BedDouble size={16} /></b></span>}
        {pins.map((pin, index) => <span key={pin.id} className="tile-map__pin" style={{ left: points[index].x, top: points[index].y }}>
          <b data-day={(pin.day - 1) % 4}>{pin.number}</b>
          {sides[index] && <span className={`tile-map__label tile-map__label--${sides[index]}`}><strong>{pin.label}</strong>Day {pin.day}</span>}
        </span>)}
      </div>}
    </div>
    <div className="tile-map__zoom">
      <button type="button" aria-label="Zoom in" disabled={zoom >= MAX_ZOOM} onClick={() => setZoomStep((step) => step + 1)}><Plus size={17} aria-hidden="true" /></button>
      <button type="button" aria-label="Zoom out" disabled={zoom <= 1} onClick={() => setZoomStep((step) => step - 1)}><Minus size={17} aria-hidden="true" /></button>
    </div>
    <p className="tile-map__credit">© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors<span className="visually-hidden"> (opens in a new tab)</span></a></p>
  </div>;
}
