import { beforeEach, expect, test } from "vitest";
import type { Session, Step, StepGroup, Zones } from "./api";
import { estimateDistanceKm, savePrefill, takePrefill } from "./sessionRoute";

const ZONES: Zones = {
  pace: { récup: [390, 435], EF: [360, 396], marathon: [329, 347], seuil: [304, 319], VMA: [264, 279] },
  hr: { Z2: [134, 148] },
  source: [],
};

const run = (steps: (Step | StepGroup)[], over: Partial<Session> = {}): Session => ({
  id: 1, order: 1, type: "EF", title: "", description: "", target_kind: "pace", status: "todo", suggested_day: "lundi",
  sport: "run", scheduled_date: null, chaining_note: null, sync_error: null, steps, ...over,
});

test("somme durées à l'allure du milieu de zone et distances, arrondie au 0,5 km", () => {
  const steps: (Step | StepGroup)[] = [
    { kind: "warmup", duration_s: 1200, zone: "EF" },
    { repeat: 6, steps: [{ kind: "active", distance_m: 1000, zone: "VMA" }, { kind: "recovery", duration_s: 120, zone: "récup" }] },
    { kind: "cooldown", duration_s: 600, zone: "EF" },
  ];
  expect(estimateDistanceKm(run(steps), ZONES, null)).toBe(12.5); // 3,17 + 6×1,29 + 1,59
});

test("bornée à 3–60 km", () => {
  expect(estimateDistanceKm(run([{ kind: "active", duration_s: 600, zone: "EF" }]), ZONES, null)).toBe(3);
  expect(estimateDistanceKm(run([{ kind: "active", duration_s: 7 * 3600, zone: "EF" }]), ZONES, null)).toBe(60);
});

test("séance en FC : zone assimilée à une allure, sans zone EF", () => {
  const hr = { target_kind: "hr" as const };
  expect(estimateDistanceKm(run([{ kind: "active", duration_s: 3780, zone: "Z2" }], hr), ZONES, null)).toBe(10); // 3780 ÷ 378
  expect(estimateDistanceKm(run([{ kind: "active", duration_s: 3780, zone: null }], hr), ZONES, null)).toBe(10);
});

test("séance en FC avec D+ : allure trail, sinon allure de zone", () => {
  const trail = run([{ kind: "active", duration_s: 3600, zone: "Z2" }], { target_kind: "hr", d_plus_m: 600 });
  expect(estimateDistanceKm(trail, ZONES, 450)).toBe(8);
  expect(estimateDistanceKm(trail, ZONES, null)).toBe(9.5);
  expect(estimateDistanceKm({ ...trail, d_plus_m: null }, ZONES, 450)).toBe(9.5);
});

test("null : vélo, rien à courir, ou allure inconnue", () => {
  const ef: Step[] = [{ kind: "active", duration_s: 3600, zone: "EF" }];
  expect(estimateDistanceKm(run(ef, { sport: "bike" }), ZONES, null)).toBeNull();
  expect(estimateDistanceKm(run([{ kind: "active", zone: "EF" }]), ZONES, null)).toBeNull(); // étape ouverte : 0 m
  expect(estimateDistanceKm(run([]), ZONES, null)).toBeNull();
  expect(estimateDistanceKm(run(ef), null, null)).toBeNull();
  expect(estimateDistanceKm(run(ef), { ...ZONES, pace: null }, null)).toBeNull();
});

test("une séance tout en distance n'a pas besoin des zones", () => {
  expect(estimateDistanceKm(run([{ kind: "active", distance_m: 8000, zone: null }]), null, null)).toBe(8);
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
