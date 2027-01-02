import { describe, expect, it } from "vitest";
import { parseLatLng } from "./stop-location";

describe("parseLatLng", () => {
  it("reads a plain pair, Arabic digits and the Arabic comma", () => {
    expect(parseLatLng("30.0444, 31.2357")).toEqual({ lat: 30.0444, lng: 31.2357 });
    expect(parseLatLng("٣٠٫٠٤٤٤، ٣١٫٢٣٥٧")).toEqual({ lat: 30.0444, lng: 31.2357 });
  });

  it("reads Google Maps and OpenStreetMap links", () => {
    expect(parseLatLng("https://www.google.com/maps/@30.1,31.3,17z")).toEqual({
      lat: 30.1,
      lng: 31.3,
    });
    expect(parseLatLng("https://www.google.com/maps/place/x/data=!3d30.25!4d31.75")).toEqual({
      lat: 30.25,
      lng: 31.75,
    });
    expect(parseLatLng("https://maps.google.com/?q=30.2,31.4")).toEqual({ lat: 30.2, lng: 31.4 });
    expect(parseLatLng("https://www.openstreetmap.org/#map=17/30.05/31.24")).toEqual({
      lat: 30.05,
      lng: 31.24,
    });
  });

  it("swaps a pair pasted lng first, and refuses points outside Egypt", () => {
    expect(parseLatLng("32.5, 29.9")).toEqual({ lat: 29.9, lng: 32.5 });
    expect(parseLatLng("48.85, 2.35")).toBeNull();
    expect(parseLatLng("hello")).toBeNull();
  });
});
