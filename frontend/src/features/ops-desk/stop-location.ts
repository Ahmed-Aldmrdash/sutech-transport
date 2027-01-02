import { EGYPT_BOUNDS } from "./schema";

export interface LatLng {
  lat: number;
  lng: number;
}

const NUMBER = String.raw`(-?\d{1,3}(?:\.\d+)?)`;
/** Where a point hides in the links people copy from Google Maps or OpenStreetMap. */
const PATTERNS = [
  new RegExp(String.raw`!3d${NUMBER}!4d${NUMBER}`),
  new RegExp(String.raw`@${NUMBER},${NUMBER}`),
  new RegExp(
    String.raw`[?&](?:q|query|ll|destination|mlat)=${NUMBER}(?:,|%2C|&mlon=)${NUMBER}`,
    "i",
  ),
  new RegExp(String.raw`#map=\d+/${NUMBER}/${NUMBER}`),
  new RegExp(String.raw`^\s*${NUMBER}\s*[,،\s]\s*${NUMBER}\s*$`),
];

/**
 * Reads a point from what the office pastes: "30.0444, 31.2357", Arabic digits, or a Google
 * Maps / OpenStreetMap link. A pair that lands outside Egypt but fits when swapped is swapped
 * (people often paste lng first). null when nothing sensible is found.
 */
export function parseLatLng(input: string): LatLng | null {
  const text = input
    .trim()
    .replace(/[٠-٩]/g, (digit) => String(digit.charCodeAt(0) - 0x0660))
    .replace(/٫/g, ".");
  for (const pattern of PATTERNS) {
    const match = pattern.exec(text);
    if (!match) continue;
    const a = Number(match[1]);
    const b = Number(match[2]);
    if (inEgypt(a, b)) return { lat: a, lng: b };
    if (inEgypt(b, a)) return { lat: b, lng: a };
    return null;
  }
  return null;
}

function inEgypt(lat: number, lng: number): boolean {
  return (
    lat >= EGYPT_BOUNDS.lat[0] &&
    lat <= EGYPT_BOUNDS.lat[1] &&
    lng >= EGYPT_BOUNDS.lng[0] &&
    lng <= EGYPT_BOUNDS.lng[1]
  );
}

export function mapLink({ lat, lng }: LatLng): string {
  return `https://www.google.com/maps?q=${lat.toFixed(6)},${lng.toFixed(6)}`;
}
