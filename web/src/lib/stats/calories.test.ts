import { describe, expect, it } from "vitest";
import type { StatActivity } from "../api";
import {
  bestBucketText,
  calorieKpis,
  caloriesBySport,
  caloriesPerHour,
  missingCalories,
  perHourText,
  shareLabel,
  topSessions,
} from "./calories";

function act(date: string, kcal: number | null, over: Partial<StatActivity> = {}): StatActivity {
  return {
    id: 1, garmin_id: 1, date, start: null, name: null, family: "run", type_key: "running",
    duration_s: 3600, distance_m: 10000, d_plus_m: null, avg_hr: null, max_hr: null,
    vo2max: null, hr_zones_s: null, race: null, calories: kcal === null ? null : kcal + 80,
    active_calories: kcal, ...over,
  };
}
const crossfit = (date: string, kcal: number | null, over: Partial<StatActivity> = {}) =>
  act(date, kcal, { family: "strength", type_key: "indoor_cardio", distance_m: null, ...over });

describe("calorieKpis", () => {
  const p = { from: "2026-11-01", to: "2026-11-10" }; // 10 jours
  it("total, par jour, par séance et par heure, séances sans calories écartées", () => {
    const cur = [act("2026-11-02", 600), crossfit("2026-11-03", 400, { duration_s: 1800 }), act("2026-11-04", null)];
    const k = Object.fromEntries(calorieKpis(cur, [act("2026-10-25", 500)], p).map((x) => [x.key, x]));
    expect(k.total).toEqual({ key: "total", value: 1000, delta: 1 });
    expect(k.per_day.value).toBe(100);
    expect(k.per_session.value).toBe(500);
    expect(k.per_hour.value).toBeCloseTo(1000 / 1.5);
    expect(k.per_session.delta).toBe(0);
  });
  it("aucune calorie : valeurs nulles, sauf le total à 0", () => {
    const k = Object.fromEntries(calorieKpis([act("2026-11-02", null)], null, p).map((x) => [x.key, x]));
    expect(k.total.value).toBe(0);
    expect(k.per_session.value).toBeNull();
    expect(k.per_hour.value).toBeNull();
    expect(k.total.delta).toBeNull();
  });
});

it("caloriesBySport : calories et part par groupe, décroissantes", () => {
  const r = caloriesBySport([act("2026-11-02", 600), crossfit("2026-11-03", 300), crossfit("2026-11-04", 100)]);
  expect(r).toEqual([
    { group: "running", kcal: 600, share: 0.6 },
    { group: "crossfit", kcal: 400, share: 0.4 },
  ]);
});

it("caloriesPerHour : au moins 3 séances avec calories et durée par groupe", () => {
  const acts = [
    act("2026-11-02", 800), act("2026-11-03", 800), act("2026-11-04", 800),
    crossfit("2026-11-05", 300, { duration_s: 1800 }), crossfit("2026-11-06", 300, { duration_s: 1800 }),
    crossfit("2026-11-07", 300, { duration_s: 1800 }),
    act("2026-11-08", 500, { family: "bike", type_key: "cycling" }),
  ];
  expect(caloriesPerHour(acts)).toEqual([
    { group: "running", perHour: 800 },
    { group: "crossfit", perHour: 600 },
  ]);
});

it("topSessions : les plus énergivores, sans calories écartées", () => {
  const acts = [act("2026-11-02", 300, { id: 1 }), act("2026-11-03", 900, { id: 2 }), act("2026-11-04", null, { id: 3 }), act("2026-11-05", 500, { id: 4 })];
  expect(topSessions(acts, 2).map((a) => a.id)).toEqual([2, 4]);
});

it("missingCalories compte les séances sans calories actives", () => {
  expect(missingCalories([act("2026-11-02", 300), act("2026-11-03", null)])).toBe(1);
});

describe("bestBucketText", () => {
  it("semaine la plus active et part du crossfit", () => {
    const text = bestBucketText({
      bucket: "week",
      labels: ["2026-11-02", "2026-11-09"],
      series: [
        { group: "running", values: [1000, 2000] },
        { group: "crossfit", values: [500, 1000] },
      ],
    })?.replace(/\s/g, " ");
    expect(text).toBe("Ta semaine la plus active : celle du 9 nov., avec 3 000 kcal, dont 33 % en crossfit.");
  });
  it("mois, sans crossfit", () => {
    expect(bestBucketText({ bucket: "month", labels: ["2026-10"], series: [{ group: "running", values: [12000] }] })?.replace(/\s/g, " "))
      .toBe("Ton mois le plus actif : oct. 2026, avec 12 000 kcal.");
  });
  it("rien sans calories", () => {
    expect(bestBucketText({ bucket: "week", labels: ["2026-11-02"], series: [] })).toBeNull();
  });
});

it("perHourText compare le crossfit à la course", () => {
  expect(perHourText([{ group: "running", perHour: 800 }, { group: "crossfit", perHour: 600 }]))
    .toBe("Une heure de crossfit dépense 25 % de moins qu'une heure de course.");
  expect(perHourText([{ group: "running", perHour: 800 }, { group: "crossfit", perHour: 760 }]))
    .toBe("Une heure de crossfit dépense à peu près autant qu'une heure de course.");
  expect(perHourText([{ group: "crossfit", perHour: 600 }])).toBeNull();
});

it("shareLabel : une part non nulle n'affiche jamais 0 %", () => {
  expect(shareLabel(0.88)).toBe("88 %");
  expect(shareLabel(0.0007)).toBe("< 1 %");
  expect(shareLabel(0)).toBe("0 %");
});
