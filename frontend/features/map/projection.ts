export const TILE = 256;
export const MAX_ZOOM = 18;
type Position = { latitude: number; longitude: number };

/** Web Mercator, in pixels of the whole world at this zoom. */
export function project({ latitude, longitude }: Position, zoom: number): { x: number; y: number } {
  const size = TILE * 2 ** zoom;
  const sine = Math.sin((Math.max(-85, Math.min(85, latitude)) * Math.PI) / 180);
  return { x: ((longitude + 180) / 360) * size, y: (0.5 - Math.log((1 + sine) / (1 - sine)) / (4 * Math.PI)) * size };
}

/** The closest zoom at which every place fits, and the middle of the places in pixels at zoom 0. */
export function fit(places: Position[], width: number, height: number): { zoom: number; center: { x: number; y: number } } {
  const points = places.map((place) => project(place, 0));
  const xs = points.map((point) => point.x), ys = points.map((point) => point.y);
  const [left, right, top, bottom] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  let zoom = 15;
  while (zoom > 1 && ((right - left) * 2 ** zoom > width || (bottom - top) * 2 ** zoom > height)) zoom -= 1;
  return { zoom, center: { x: (left + right) / 2, y: (top + bottom) / 2 } };
}

/** Only the tiles that are on screen: the tile server allows no loading ahead. */
export function visibleTiles(center: { x: number; y: number }, zoom: number, width: number, height: number): { x: number; y: number; left: number; top: number }[] {
  const middle = { x: center.x * 2 ** zoom, y: center.y * 2 ** zoom };
  const count = 2 ** zoom;
  const tiles = [];
  for (let y = Math.floor((middle.y - height / 2) / TILE); y * TILE < middle.y + height / 2; y += 1) {
    for (let x = Math.floor((middle.x - width / 2) / TILE); x * TILE < middle.x + width / 2; x += 1) {
      if (y >= 0 && y < count) tiles.push({ x, y, left: x * TILE - middle.x, top: y * TILE - middle.y });
    }
  }
  return tiles;
}

const LABEL = { width: 124, height: 36 };
/** Labels go to the right of a pin, or to the left of it, or away when they would cover something. */
export function labelSides(pins: { x: number; y: number }[], width: number, others: { x: number; y: number }[] = []): ("left" | "right" | null)[] {
  const taken = [...pins, ...others].map((pin) => ({ left: pin.x - 15, right: pin.x + 15, top: pin.y - 15, bottom: pin.y + 15 }));
  return pins.map((pin, index) => {
    for (const side of ["right", "left"] as const) {
      const left = side === "right" ? pin.x + 18 : pin.x - 18 - LABEL.width;
      const box = { left, right: left + LABEL.width, top: pin.y - LABEL.height / 2, bottom: pin.y + LABEL.height / 2 };
      const free = box.left >= -width / 2 + 4 && box.right <= width / 2 - 4
        && taken.every((other, place) => place === index || other.right < box.left || other.left > box.right || other.bottom < box.top || other.top > box.bottom);
      if (free) { taken.push(box); return side; }
    }
    return null;
  });
}
