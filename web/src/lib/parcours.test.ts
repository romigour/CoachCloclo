import { expect, test } from "vitest";
import type { PathSection } from "./api";
import {
  alongM, bearing, distanceM, fmtKm, fmtShare, kmMarks, lengthM, mToProfileKm, nearestOnLine, pointAt, profileKmToM,
  PATH_CLASSES, pathStyle, pathWeight, ROUTE_COLOR, UNLINKED_COLOR,
} from "./parcours";

test("formats français", () => {
  expect(fmtKm(12.2)).toBe("12,2 km");
  expect(fmtKm(12)).toBe("12,0 km");
  expect(fmtShare(0.916)).toBe("92 %");
  expect(fmtShare(0.03)).toBe("3 %");
});

// Ligne plein est sur l'équateur : 1° de longitude ≈ 111,2 km.
const line: [number, number][] = [[0, 0], [0, 0.01], [0, 0.03]];

test("distance et cap", () => {
  expect(distanceM([0, 0], [0, 0.01])).toBeCloseTo(1112, -1);
  expect(bearing([0, 0], [0, 0.01])).toBeCloseTo(90);
  expect(bearing([0, 0], [0.01, 0])).toBeCloseTo(0);
});

test("bornes tous les kilomètres", () => {
  const marks = kmMarks(line); // ≈ 3,34 km
  expect(marks.map((m) => m.km)).toEqual([1, 2, 3]);
  expect(marks[0].lon).toBeCloseTo(0.009, 3);
  expect(marks[1].lon).toBeCloseTo(0.018, 3);
});

test("point le long du tracé", () => {
  expect(pointAt(line, 500)).toMatchObject({ lat: 0, heading: expect.closeTo(90) });
  expect(pointAt(line, 10000)).toBeNull();
});

test("nearestOnLine projette sur le segment le plus proche", () => {
  const line: [number, number][] = [[0, 0], [10, 0], [10, 10]];
  expect(nearestOnLine(line, [4, 3])).toEqual({ dist: 3, seg: 0, t: 0.4 });
  expect(nearestOnLine(line, [12, 5])).toEqual({ dist: 2, seg: 1, t: 0.5 });
  expect(nearestOnLine(line, [-5, 0])).toEqual({ dist: 5, seg: 0, t: 0 });
});

test("nearestOnLine : moins de 2 points → null ; segment nul sans NaN", () => {
  expect(nearestOnLine([[1, 1]], [0, 0])).toBeNull();
  expect(nearestOnLine([[0, 0], [0, 0], [10, 0]], [5, 1])).toEqual({ dist: 1, seg: 1, t: 0.5 });
});

test("alongM et lengthM cumulent les distances haversine", () => {
  const g: [number, number][] = [[48.84, 2.43], [48.85, 2.44], [48.84, 2.43]];
  const d = distanceM(g[0], g[1]);
  expect(lengthM(g)).toBeCloseTo(2 * d, 6);
  expect(alongM(g, 1, 0.5)).toBeCloseTo(1.5 * d, 6);
  expect(alongM(g, 0, 0)).toBe(0);
});

test("conversion km du profil ↔ mètres du tracé, en proportion et bornée", () => {
  expect(profileKmToM(6.1, 12.2, 2000)).toBeCloseTo(1000, 6);
  expect(profileKmToM(20, 12.2, 2000)).toBe(2000);
  expect(profileKmToM(-1, 12.2, 2000)).toBe(0);
  expect(profileKmToM(3, 0, 2000)).toBe(0);
  expect(mToProfileKm(1000, 2000, 12.2)).toBeCloseTo(6.1, 6);
  expect(mToProfileKm(5000, 2000, 12.2)).toBe(12.2);
  expect(mToProfileKm(10, 0, 12.2)).toBe(0);
});

const section = (over: Partial<PathSection> = {}): PathSection => ({
  geometry: [[48, 2], [48.001, 2]], cls: "car_free", forest_share: 0, linked: true, name: null, oneway: false, no_waypoint: false,
  ...over,
});

test("pathStyle : couleur de la classe, gris si non relié, forêt à partir de 50 %", () => {
  expect(pathStyle(section()).color).toBe("#1b7a3a");
  expect(pathStyle(section({ linked: false })).color).toBe(UNLINKED_COLOR);
  expect(pathStyle(section({ forest_share: 0.5 })).forest).toBe(true);
  expect(pathStyle(section({ forest_share: 0.49 })).forest).toBe(false);
  expect(pathStyle(section({ cls: "steps" })).dash).toBe("2 4");
  expect(pathStyle(section({ cls: "road" })).dash).toBeUndefined();
});

test("pathWeight borné et croissant", () => {
  expect(pathWeight(10)).toBe(1.5);
  expect(pathWeight(12)).toBe(1.5);
  expect(pathWeight(17)).toBe(4);
  expect(pathWeight(19)).toBe(4);
  expect(pathWeight(14.5)).toBeGreaterThan(1.5);
  expect(pathWeight(14.5)).toBeLessThan(4);
});

test("aucune couleur de classe ne reprend celle du tracé choisi", () => {
  expect(PATH_CLASSES.map((c) => c.cls)).toEqual(["car_free", "quasi_car_free", "small_road", "road", "major_road", "steps"]);
  expect(PATH_CLASSES.every((c) => c.color !== ROUTE_COLOR)).toBe(true);
});
