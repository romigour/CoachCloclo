import { describe, expect, it } from "vitest";
import type { StatActivity } from "../api";
import {
  crossfitIntensity,
  crossfitShareText,
  groupOf,
  groupSeries,
  intensityText,
  kindOf,
  otherSports,
  recentSessions,
  sportKpis,
  sportSplit,
  weekdayCounts,
  weekdayText,
} from "./sports";

function act(date: string, over: Partial<StatActivity> = {}): StatActivity {
  return {
    id: 1, garmin_id: 1, date, start: null, name: null, family: "strength", type_key: "indoor_cardio",
    duration_s: 3600, distance_m: null, d_plus_m: null, avg_hr: null, max_hr: null,
    vo2max: null, hr_zones_s: null, race: null, calories: null, active_calories: null, ...over,
  };
}
const run = (date: string, over: Partial<StatActivity> = {}) =>
  act(date, { family: "run", type_key: "running", distance_m: 10000, ...over });

describe("kindOf", () => {
  it("cardio en salle et HIIT : crossfit", () => {
    expect(kindOf(act("2026-11-02"))).toBe("crossfit");
    expect(kindOf(act("2026-11-02", { type_key: "hiit" }))).toBe("crossfit");
  });
  it("nom contenant crossfit ou WOD : crossfit, quel que soit le type", () => {
    expect(kindOf(act("2026-11-02", { type_key: "strength_training", name: "WOD du jour" }))).toBe("crossfit");
    expect(kindOf(act("2026-11-02", { type_key: "other", family: "other", name: "CrossFit Box" }))).toBe("crossfit");
  });
  it("renfo, vélo, natation, marche, autre", () => {
    expect(kindOf(act("2026-11-02", { type_key: "strength_training" }))).toBe("strength");
    expect(kindOf(act("2026-11-02", { type_key: "yoga" }))).toBe("strength");
    expect(kindOf(act("2026-11-02", { type_key: "cycling", family: "bike" }))).toBe("bike");
    expect(kindOf(act("2026-11-02", { type_key: "lap_swimming", family: "swim" }))).toBe("swim");
    expect(kindOf(act("2026-11-02", { type_key: "hiking", family: "walk" }))).toBe("walk");
    expect(kindOf(act("2026-11-02", { type_key: "golf", family: "other" }))).toBe("other");
  });
  it("course et trail : aucun autre sport", () => {
    expect(kindOf(run("2026-11-02"))).toBeNull();
    expect(kindOf(run("2026-11-02", { family: "trail", type_key: "trail_running" }))).toBeNull();
  });
  it("groupOf range course et trail ensemble", () => {
    expect(groupOf(run("2026-11-02", { family: "trail" }))).toBe("running");
    expect(groupOf(act("2026-11-02"))).toBe("crossfit");
  });
});

it("otherSports écarte la course et le trail", () => {
  const acts = [run("2026-11-02"), act("2026-11-03")];
  expect(otherSports(acts)).toEqual([acts[1]]);
});

describe("sportKpis", () => {
  const p = { from: "2026-11-02", to: "2026-11-15" }; // 14 jours
  it("séances de crossfit, heures hors course, séances par semaine, FC du crossfit", () => {
    const cur = [
      act("2026-11-02", { avg_hr: 150, duration_s: 3600 }),
      act("2026-11-05", { avg_hr: 120, duration_s: 1800 }),
      act("2026-11-06", { type_key: "cycling", family: "bike", duration_s: 7200, avg_hr: 110 }),
      run("2026-11-07"),
    ];
    const prev = [act("2026-10-25")];
    const k = Object.fromEntries(sportKpis(cur, prev, p).map((x) => [x.key, x]));
    expect(k.crossfit).toEqual({ key: "crossfit", value: 2, delta: 1 });
    expect(k.hours.value).toBe(3.5);
    expect(k.per_week.value).toBe(1.5);
    expect(k.crossfit_hr.value).toBe(140); // pondérée par la durée
    expect(k.crossfit_hr.delta).toBeNull(); // aucune FC avant
  });
  it("sans période précédente : pas de variation ; sans FC : valeur nulle", () => {
    const k = Object.fromEntries(sportKpis([act("2026-11-02")], null, p).map((x) => [x.key, x]));
    expect(k.crossfit.delta).toBeNull();
    expect(k.crossfit_hr.value).toBeNull();
  });
});

describe("groupSeries", () => {
  it("cumule la valeur par semaine et par groupe, semaines vides à 0", () => {
    const p = { from: "2026-11-02", to: "2026-11-22" };
    const r = groupSeries([act("2026-11-03"), act("2026-11-17"), run("2026-11-18")], p, (a) => (a.duration_s ?? 0) / 3600);
    expect(r.bucket).toBe("week");
    expect(r.labels).toEqual(["2026-11-02", "2026-11-09", "2026-11-16"]);
    expect(r.series).toEqual([
      { group: "running", values: [0, 0, 1] },
      { group: "crossfit", values: [1, 0, 1] },
    ]);
  });
});

it("sportSplit : heures et séances par sport, décroissantes, sans la course", () => {
  const r = sportSplit([act("2026-11-02"), act("2026-11-03", { type_key: "cycling", family: "bike", duration_s: 9000 }), run("2026-11-04")]);
  expect(r).toEqual([
    { kind: "bike", hours: 2.5, sessions: 1 },
    { kind: "crossfit", hours: 1, sessions: 1 },
  ]);
});

describe("crossfitIntensity", () => {
  it("répartition des zones, FC moyenne et max moyenne du crossfit", () => {
    const r = crossfitIntensity([
      act("2026-11-02", { hr_zones_s: [0, 720, 720, 1080, 1080], avg_hr: 150, max_hr: 180 }),
      act("2026-11-03", { hr_zones_s: [0, 0, 0, 0, 0], avg_hr: 130, max_hr: 170 }),
      act("2026-11-04", { type_key: "cycling", family: "bike", hr_zones_s: [3600, 0, 0, 0, 0] }),
    ]);
    expect(r.sessions).toBe(2);
    expect(r.split).toEqual({ easy: 0.2, moderate: 0.2, hard: 0.6 });
    expect(r.avgHr).toBe(140);
    expect(r.maxHr).toBe(175);
  });
  it("moins de la moitié des séances avec zones : pas de répartition", () => {
    const r = crossfitIntensity([act("2026-11-02", { hr_zones_s: [0, 0, 0, 100, 0] }), act("2026-11-03"), act("2026-11-04")]);
    expect(r.split).toBeNull();
  });
});

it("weekdayCounts compte les séances du lundi au dimanche", () => {
  // 2026-11-02 est un lundi, 2026-11-08 un dimanche
  expect(weekdayCounts([act("2026-11-02"), act("2026-11-08"), act("2026-11-09")])).toEqual([2, 0, 0, 0, 0, 0, 1]);
});

it("recentSessions : les plus récentes d'abord", () => {
  const acts = [act("2026-11-02", { id: 1 }), act("2026-11-05", { id: 2 }), act("2026-11-03", { id: 3 })];
  expect(recentSessions(acts, 2).map((a) => a.id)).toEqual([2, 3]);
});

describe("phrases", () => {
  it("part du crossfit", () => {
    expect(crossfitShareText([{ kind: "crossfit", hours: 3, sessions: 3 }, { kind: "bike", hours: 1, sessions: 1 }]))
      .toBe("Le crossfit fait 75 % de tes heures hors course.");
    expect(crossfitShareText([{ kind: "bike", hours: 1, sessions: 1 }])).toBeNull();
  });
  it("jours d'entraînement : deux jours dominants, au moins 6 séances", () => {
    expect(weekdayText([0, 4, 0, 3, 0, 1, 0])).toBe("Tu t'entraînes surtout le mardi et le jeudi.");
    expect(weekdayText([1, 1, 1, 1, 1, 1, 1])).toBeNull();
    expect(weekdayText([0, 3, 0, 2, 0, 0, 0])).toBeNull();
  });
  it("intensité du crossfit", () => {
    expect(intensityText({ easy: 0.1, moderate: 0.3, hard: 0.6 })).toBe(
      "Ton crossfit est surtout en zone haute (Z4-5) : prévois une journée légère avant une séance de qualité en course.",
    );
    expect(intensityText({ easy: 0.6, moderate: 0.3, hard: 0.1 })).toBe("Ton crossfit reste surtout en zone facile (Z1-2).");
    expect(intensityText({ easy: 0.3, moderate: 0.4, hard: 0.3 })).toBe("Ton crossfit mélange les intensités, sans zone dominante.");
    expect(intensityText(null)).toBeNull();
  });
});
