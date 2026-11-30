import { expect, test } from "vitest";
import { bearing, distanceM, fmtKm, fmtShare, kmMarks, pointAt } from "./parcours";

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
