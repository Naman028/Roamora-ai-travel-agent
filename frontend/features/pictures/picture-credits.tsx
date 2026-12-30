import type { Picture } from "./use-pictures";

export function PictureCredits({ pictures }: { pictures: { place: string; picture: Picture }[] }) {
  const shown = [...new Map(pictures.map((item) => [item.picture.url, item])).values()];
  if (shown.length === 0) return null;
  return <p className="picture-credits">Photos from Wikimedia Commons: {shown.map(({ place, picture }, index) => <span key={picture.url}>{index > 0 && " · "}
    <a href={picture.page} target="_blank" rel="noopener noreferrer">{place}<span className="visually-hidden"> (opens in a new tab)</span></a>, {picture.author}, {picture.licence}</span>)}</p>;
}
