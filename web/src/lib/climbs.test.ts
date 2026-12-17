import { expect, test } from "vitest";
import type { Climb } from "./api";
import {
  climbFacts, climbLabels, climbRef, DEFAULT_FILTERS, GRADE_BANDS, gradeColor, miniProfile, pickClimbs, SORTS, type ClimbFilters,
} from "./climbs";

let n = 0;
function climb(over: Partial<Climb> = {}): Climb {
  n += 1;
  return {
    id: `c${n}`, name: `Rue ${n}`, length_m: 600, up_m: 60, grade: 0.06, car_free_share: 1, forest_share: 0, distance_km: n / 10,
    bottom: { lat: 48.7, lon: 6.1 }, top: { lat: 48.71, lon: 6.1 }, geometry: [[48.7, 6.1], [48.71, 6.1]],
    profile: [{ km: 0, ele_m: 200 }, { km: 0.6, ele_m: 260 }], ...over,
  };
}
const NONE: ClimbFilters = { steep: false, long: false, high: false, carFree: false };
/** Côtes gardées par un filtre, sans le repli. */
const kept = (all: Climb[], f: Partial<ClimbFilters>) => {
  const r = pickClimbs(all, { ...NONE, ...f }, "near");
  return r.fallback ? [] : r.climbs.map((c) => c.id);
};

test("filtres par défaut : gros D+ et sans voiture", () => {
  expect(DEFAULT_FILTERS).toEqual({ ...NONE, high: true, carFree: true });
});

test("« Courtes et raides » : 150 à 400 m, 8 % au moins", () => {
  const all = [149, 150, 400, 401].map((length_m) => climb({ length_m, grade: 0.08 }));
  const gentle = climb({ length_m: 300, grade: 0.079 });
  expect(kept([...all, gentle], { steep: true })).toEqual([all[1].id, all[2].id]);
});

test("« Longues », « Gros D+ » et « Sans voiture » à leurs bornes", () => {
  const long = [999, 1000].map((length_m) => climb({ length_m }));
  expect(kept(long, { long: true })).toEqual([long[1].id]);
  const high = [99, 100].map((up_m) => climb({ up_m }));
  expect(kept(high, { high: true })).toEqual([high[1].id]);
  const free = [0.79, 0.8].map((car_free_share) => climb({ car_free_share }));
  expect(kept(free, { carFree: true })).toEqual([free[1].id]);
});

test("les types s'ajoutent, « Sans voiture » restreint, aucun type : toutes", () => {
  const long = climb({ length_m: 2000 });
  const steep = climb({ length_m: 200, grade: 0.1, car_free_share: 0 });
  const plain = climb();
  const all = [long, steep, plain];
  expect(kept(all, { long: true, steep: true })).toEqual([long.id, steep.id]);
  expect(kept(all, { long: true, steep: true, carFree: true })).toEqual([long.id]);
  expect(kept(all, {})).toEqual(all.map((c) => c.id));
  expect(kept(all, { carFree: true })).toEqual([long.id, plain.id]);
});

test("aucune côte de ce type : les 10 plus gros D+ de toute la recherche", () => {
  const all = Array.from({ length: 12 }, (_, i) => climb({ up_m: 30 + i, car_free_share: 0 }));
  const { climbs, fallback } = pickClimbs(all, DEFAULT_FILTERS, "near");
  expect(fallback).toBe(true);
  expect(climbs.map((c) => c.up_m)).toEqual([41, 40, 39, 38, 37, 36, 35, 34, 33, 32]);
  expect(pickClimbs([], DEFAULT_FILTERS, "near").climbs).toEqual([]);
});

test("quatre tris, les plus proches d'abord à égalité ; la liste reçue n'est pas modifiée", () => {
  const a = climb({ distance_km: 3, grade: 0.12, length_m: 500, up_m: 60 });
  const b = climb({ distance_km: 1, grade: 0.05, length_m: 2000, up_m: 100 });
  const c = climb({ distance_km: 2, grade: 0.05, length_m: 1500, up_m: 150 });
  const all = [a, b, c];
  const order = (key: (typeof SORTS)[number]["key"]) => pickClimbs(all, NONE, key).climbs.map((x) => x.id);
  expect(order("near")).toEqual([b.id, c.id, a.id]);
  expect(order("steep")).toEqual([a.id, b.id, c.id]);
  expect(order("long")).toEqual([b.id, c.id, a.id]);
  expect(order("high")).toEqual([c.id, b.id, a.id]);
  expect(all).toEqual([a, b, c]);
  expect(SORTS.map((s) => s.label)).toEqual(["Les plus proches", "Les plus raides", "Les plus longues", "Le plus de D+"]);
});

test("côtes de même nom : numérotées par distance, quel que soit le tri", () => {
  const far = climb({ name: "Rue des Prés", distance_km: 4 });
  const near = climb({ name: "Rue des Prés", distance_km: 1 });
  const alone = climb({ name: "Sentier du Goulot" });
  const labels = climbLabels([far, alone, near]);
  expect(labels.get(near.id)).toBe("Rue des Prés (1)");
  expect(labels.get(far.id)).toBe("Rue des Prés (2)");
  expect(labels.get(alone.id)).toBe("Sentier du Goulot");
  expect(climbLabels([far, alone]).get(far.id)).toBe("Rue des Prés");
});

test("une couleur par bande de pente", () => {
  expect(GRADE_BANDS.map((b) => b.label)).toEqual(["4-6 %", "6-9 %", "9-12 %", "> 12 %"]);
  expect([0.04, 0.059, 0.06, 0.089, 0.09, 0.119, 0.12, 0.3].map(gradeColor)).toEqual([
    "#e9963f", "#e9963f", "#d4481a", "#d4481a", "#97240f", "#97240f", "#4d0d1c", "#4d0d1c",
  ]);
  expect(gradeColor(0.039)).toBe("#e9963f"); // pente arrondie juste sous 4 %
});

test("faits d'une côte : longueur, D+, distance au centre", () => {
  // espaces insécables : la ligne se coupe entre deux faits, jamais entre un nombre et son unité
  const facts = (over: Partial<Climb>) => climbFacts(climb(over)).replaceAll("\u00a0", "_");
  expect(facts({ length_m: 1234, up_m: 123, distance_km: 1.84 })).toBe("1,2_km · +123_m · à_1,8_km");
  expect(facts({ length_m: 350, up_m: 40, distance_km: 0.4 })).toBe("350_m · +40_m · à_0,4_km");
});

test("mini-profil : du bas à gauche au haut à droite, sans trou pour une côte plate ou un seul point", () => {
  const c = climb({ profile: [{ km: 0, ele_m: 200 }, { km: 0.3, ele_m: 250 }, { km: 0.6, ele_m: 300 }] });
  expect(miniProfile(c, 40, 20)).toBe("0,20 20,10 40,0");
  expect(miniProfile(climb({ profile: [{ km: 0, ele_m: 200 }, { km: 1, ele_m: 200 }] }), 40, 20)).toBe("0,20 40,20");
  expect(miniProfile(climb({ profile: [{ km: 0, ele_m: 200 }] }), 40, 20)).toBe("0,20");
  expect(miniProfile(climb({ profile: [] }), 40, 20)).toBe("");
});

test("côte envoyée au serveur : bas, haut et longueur seulement", () => {
  const c = climb();
  expect(climbRef(c)).toEqual({ bottom: c.bottom, top: c.top, length_m: c.length_m });
});
