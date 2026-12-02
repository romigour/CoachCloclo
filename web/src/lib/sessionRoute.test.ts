import { beforeEach, expect, test } from "vitest";
import type { Step, StepGroup, Zones } from "./api";
import { estimateDistanceKm, savePrefill, takePrefill } from "./sessionRoute";

const ZONES: Zones = {
  pace: { récup: [390, 435], EF: [360, 396], VMA: [264, 279] },
  hr: { Z2: [134, 148] },
  source: [],
};

test("somme durées à l'allure du milieu de zone et distances, arrondie au 0,5 km", () => {
  const steps: (Step | StepGroup)[] = [
    { kind: "warmup", duration_s: 1200, zone: "EF" },
    { repeat: 6, steps: [{ kind: "active", distance_m: 1000, zone: "VMA" }, { kind: "recovery", duration_s: 120, zone: "récup" }] },
    { kind: "cooldown", duration_s: 600, zone: "EF" },
  ];
  expect(estimateDistanceKm(steps, ZONES)).toBe(12.5); // 3,17 + 6×1,29 + 1,59
});

test("bornée à 3–60 km", () => {
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: "EF" }], ZONES)).toBe(3);
  expect(estimateDistanceKm([{ kind: "active", duration_s: 7 * 3600, zone: "EF" }], ZONES)).toBe(60);
});

test("null quand une étape en durée n'a pas d'allure connue, sans zones ou sans étapes", () => {
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: "Z2" }], ZONES)).toBeNull();
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: null }], ZONES)).toBeNull();
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: "EF" }], null)).toBeNull();
  expect(estimateDistanceKm([{ kind: "active", duration_s: 600, zone: "EF" }], { ...ZONES, pace: null })).toBeNull();
  expect(estimateDistanceKm([], ZONES)).toBeNull();
});

test("une séance tout en distance n'a pas besoin des zones", () => {
  expect(estimateDistanceKm([{ kind: "active", distance_m: 8000, zone: null }], null)).toBe(8);
});

beforeEach(() => sessionStorage.clear());

test("bon de commande lu une seule fois", () => {
  savePrefill({ distance_km: 12.5, d_plus_m: 150 });
  expect(takePrefill()).toEqual({ distance_km: 12.5, d_plus_m: 150 });
  expect(takePrefill()).toBeNull();
});

test("bon de commande illisible : null, et effacé", () => {
  sessionStorage.setItem("parcours.prefill", "{oups");
  expect(takePrefill()).toBeNull();
  expect(sessionStorage.getItem("parcours.prefill")).toBeNull();
});
