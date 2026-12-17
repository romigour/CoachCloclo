import { expect, test } from "vitest";
import type { PathSection, RoutePoi, RouteProposal, RouteRequest } from "./api";
import {
  alongM, bearing, distanceM, fmtKm, fmtShare, kmMarks, lengthM, mToProfileKm, nearestOnLine, pointAt, profileKmToM,
  decodeWays, groupPaths, natureLine, poiLine, poiMarkers, proposalTitle, PATH_CLASSES, pathStyle, pathWeight, repeatLine, requestSummary,
  CLIMB_STEPS, directionTo, DIRECTIONS, requestZone, sectorOutline, STAGES, STEPS,
  ROUTE_COLOR, UNLINKED_COLOR,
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
  geometry: [[48, 2], [48.001, 2]], cls: "car_free", forest_share: 0, linked: true, oneway: false, no_waypoint: false,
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

test("decodeWays : classes, drapeaux, forêt en %, coordonnées en différences", () => {
  const layer = decodeWays({
    classes: ["car_free", "quasi_car_free", "small_road", "road", "major_road", "steps"],
    sections: [
      [3, 1 | 2, 40, [4884000, 243000, 100, -50, 20, 0]],
      [5, 4, 0, [4884120, 242950]],
    ],
  });
  expect(layer.sections).toEqual([
    { cls: "road", linked: true, oneway: true, no_waypoint: false, forest_share: 0.4, geometry: [[48.84, 2.43], [48.841, 2.4295], [48.8412, 2.4295]] },
    { cls: "steps", linked: false, oneway: false, no_waypoint: true, forest_share: 0, geometry: [[48.8412, 2.4295]] },
  ]);
});

test("groupPaths : une ligne par style, forêt à part, sous les traits", () => {
  const a = section({ geometry: [[1, 1], [1, 2]], forest_share: 0.6 });
  const b = section({ geometry: [[2, 1], [2, 2]] });
  const c = section({ geometry: [[3, 1], [3, 2]], linked: false });
  const d = section({ geometry: [[4, 1], [4, 2]], cls: "steps" });
  const groups = groupPaths([a, b, c, d]);
  expect(groups.map((g) => [g.color, g.dash, g.forest, g.lines.length])).toEqual([
    ["#2f6b3a", undefined, true, 1],
    ["#1b7a3a", undefined, false, 2],
    [UNLINKED_COLOR, undefined, false, 1],
    ["#7a4bb5", "2 4", false, 1],
  ]);
});

const poi = (name: string, km: number, objective = false): RoutePoi => ({
  name, category: "castle", label: "Château", lat: 48.6, lon: 6.2, km, objective,
});
const plain = {
  id: "p", name: "n", distance_km: 12.2, d_plus_m: 85, d_minus_m: 85, car_free_share: 0.9, reused_share: 0, forest_share: 0.1,
  conforming: true, issues: [], objective: null, pois: [], water_share: 0, park_share: 0, geometry: [], profile: [],
} as RouteProposal;
const chateau = poi("Château de Fléville", 5.8, true);
const withObjective: RouteProposal = { ...plain, objective: chateau, pois: [chateau, poi("Belvédère", 8.2)] };

test("proposalTitle : objectif ou distance", () => {
  expect(proposalTitle(withObjective)).toBe("Boucle · Château de Fléville");
  expect(proposalTitle(plain)).toBe("12,2 km · D+ 85 m");
});

test("natureLine : eau et parcs en km, segments nuls omis", () => {
  expect(natureLine({ ...plain, water_share: 0.254, park_share: 0 })).toBe("au bord de l'eau 3,1 km");
  expect(natureLine({ ...plain, water_share: 0.254, park_share: 0.2 })).toBe("au bord de l'eau 3,1 km · parcs 2,4 km");
  expect(natureLine({ ...plain, water_share: 0, park_share: 0.2 })).toBe("parcs 2,4 km");
  expect(natureLine({ ...plain, water_share: 0.002, park_share: 0 })).toBe("");
});

test("repeatLine : montées faites plusieurs fois, nommées selon la côte", () => {
  const twice = (...names: string[]) => repeatLine({ ...plain, repeated_climbs: names.map((name) => ({ name, times: 2 })) });
  expect(twice("Chemin d'Abron")).toBe("Montée de Chemin d'Abron faite 2 fois");
  expect(twice("Près de Rue des Lilas")).toBe("Montée près de Rue des Lilas faite 2 fois");
  expect(twice("Côte de 450 m")).toBe("Côte de 450 m faite 2 fois");
  expect(twice("Chemin d'Abron", "Côte de 450 m")).toBe("Montée de Chemin d'Abron faite 2 fois · Côte de 450 m faite 2 fois");
  // Résultat gardé d'une version précédente : champ absent.
  expect(repeatLine(plain)).toBe("");
  expect(twice()).toBe("");
});

test("poiLine et poiMarkers", () => {
  expect(poiLine(withObjective)).toBe("★ Château de Fléville (km 5,8) · Belvédère (km 8,2)");
  expect(poiLine(plain)).toBe("");
  expect(poiMarkers(withObjective).map((m) => m.objective)).toEqual([true, false]);
  expect(poiMarkers(withObjective)[0]).toMatchObject({ title: "Château de Fléville · Château · km 5,8", category: "castle" });
  expect(poiMarkers(undefined)).toEqual([]);
});

test("résumé de la demande : option point d'intérêt pour les boucles seulement", () => {
  const loop: RouteRequest = {
    kind: "loop", start: { lat: 48.7, lon: 6.2 }, distance_km: 12, elevation: { mode: "flat" },
    terrain: { car_free: true, forest: false }, count: 5, pois: true,
  };
  expect(requestSummary(loop)).toEqual({ title: "Boucle de 12 km", detail: "plat · sans voiture · par un point d'intérêt" });
  expect(requestSummary({ ...loop, pois: false }).detail).toBe("plat · sans voiture");
  const aToB: RouteRequest = { ...loop, kind: "a_to_b", end: { lat: 48.8, lon: 6.2 }, distance_km: null };
  expect(requestSummary(aToB)).toEqual({ title: "Aller simple", detail: "plat · sans voiture" });
});

test("résumé de la demande : direction et points de passage", () => {
  const loop: RouteRequest = {
    kind: "loop", start: { lat: 48.7, lon: 6.2 }, distance_km: 20, elevation: { mode: "target", d_plus_m: 600 },
    terrain: { car_free: true, forest: false }, count: 5, pois: true,
  };
  const p = { lat: 48.71, lon: 6.21 };
  expect(requestSummary({ ...loop, direction: "no", via: [p, p] })).toEqual({
    title: "Boucle de 20 km", detail: "D+ 600 m visés · vers le nord-ouest · 2 points · sans voiture",
  });
  expect(requestSummary({ ...loop, via: [p] }).detail).toBe("D+ 600 m visés · 1 point · sans voiture");
  expect(requestSummary({ ...loop, direction: "e", via: [] }).detail).toBe(
    "D+ 600 m visés · vers l'est · sans voiture · par un point d'intérêt",
  );
  // La côte choisie remplace elle aussi les points d'intérêt.
  const climb = { bottom: p, top: p, length_m: 900 };
  expect(requestSummary({ ...loop, climb }).detail).toBe("D+ 600 m visés · 1 côte · sans voiture");
  expect(requestSummary({ ...loop, climb, via: [p, p] }).detail).toBe("D+ 600 m visés · 1 côte · 2 points · sans voiture");
  // Aller simple : les points comptent, la direction est ignorée.
  const aToB: RouteRequest = { ...loop, kind: "a_to_b", end: p, distance_km: null, elevation: { mode: "flat" } };
  expect(requestSummary({ ...aToB, direction: "e", via: [p] }).detail).toBe("plat · 1 point · sans voiture");
});

/** Point à `eastKm`, `northKm` de (45, 5). */
const KM_PER_DEG = (Math.PI / 180) * 6371.0088;
const C = { lat: 45, lon: 5 };
const at = (eastKm: number, northKm: number) => ({
  lat: 45 + northKm / KM_PER_DEG, lon: 5 + eastKm / (KM_PER_DEG * Math.cos(Math.PI / 4)),
});

test("directionTo : la plus proche des huit", () => {
  for (const d of DIRECTIONS) {
    const rad = (d.bearing * Math.PI) / 180;
    expect(directionTo(C, at(3 * Math.sin(rad), 3 * Math.cos(rad)))).toBe(d.key);
  }
  const rad350 = (350 * Math.PI) / 180;
  expect(directionTo(C, at(3 * Math.sin(rad350), 3 * Math.cos(rad350)))).toBe("n");
  expect(DIRECTIONS.map((d) => d.toward)).toContain("vers l'est");
});

test("requestZone : mêmes emprises que le serveur", () => {
  /** Distances (nord, est, sud, ouest) du départ aux bords. */
  const sides = ([[s, w], [n, e]]: [[number, number], [number, number]]) =>
    [[n, 5], [45, e], [s, 5], [45, w]].map((p) => distanceM([45, 5], p as [number, number]) / 1000);
  const close = (zone: [[number, number], [number, number]], want: number[]) =>
    sides(zone).forEach((km, i) => expect(Math.abs(km - want[i])).toBeLessThan(0.03));
  close(requestZone({ start: C, distance_km: 4 }), [3, 3, 3, 3]);
  close(requestZone({ start: C, distance_km: 24 }), [6, 6, 6, 6]);
  close(requestZone({ start: C, distance_km: 60 }), [15, 15, 15, 15]);
  close(requestZone({ start: C, distance_km: 6, via: [at(6, 0)] }), [3, 8, 3, 3]);
  close(requestZone({ start: C, distance_km: 24, via: [at(3, -3)] }), [6, 6, 6, 6]);
  close(requestZone({ start: C, distance_km: 20, direction: "e" }), [5, 8, 5, 5]);
  close(requestZone({ start: C, distance_km: 20, direction: "s" }), [5, 5, 8, 5]);
  close(requestZone({ start: C, distance_km: 20, direction: "ne" }), [5.66, 5.66, 5, 5]);
  close(requestZone({ start: C, distance_km: 20, direction: "so" }), [5, 5, 5.66, 5.66]);
  close(requestZone({ start: C, distance_km: 4, direction: "n" }), [3, 3, 3, 3]);
  const climb = { bottom: at(5, 0), top: at(6, 4), length_m: 1200 };
  close(requestZone({ start: C, distance_km: 6, climb }), [6, 8, 3, 3]);
});

test("sectorOutline : part du départ, 60° de chaque côté, au rayon demandé", () => {
  const line = sectorOutline(C, { bearing: 315, radiusKm: 8 });
  expect(line[0]).toEqual([45, 5]);
  const arc = line.slice(1);
  for (const p of arc) expect(distanceM([45, 5], p) / 1000).toBeCloseTo(8, 1);
  expect(bearing([45, 5], arc[0])).toBeCloseTo(255, 0);
  expect(bearing([45, 5], arc[arc.length - 1])).toBeCloseTo(15, 0);
});

test("étapes d'une recherche de côtes", () => {
  expect(CLIMB_STEPS.map((x) => x.key)).toEqual(["zone", "graphe", "cotes"]);
  expect(CLIMB_STEPS.at(-1)!.todo).toBe("Relevé des côtes");
  expect(STAGES.cotes).toBe("Relevé des côtes…");
  for (const s of [...STEPS, ...CLIMB_STEPS]) expect(STAGES[s.key]).toBeTruthy();
});
