/** Prédicteur de temps de course (Riegel) à partir de compétitions et de records récents. */
import type { PersonalRecord, StatActivity } from "../api";
import { daysBetween } from "./filter";
import { CATEGORY_M, distanceCategory, raceRows, type DistanceCategory } from "./races";

const MAX_AGE_DAYS = 365;
const MAX_RATIO = 4.5;
const EXPONENT = 1.06;
const CATEGORIES = Object.keys(CATEGORY_M) as DistanceCategory[];

export type Reference = { category: DistanceCategory; timeS: number; date: string; source: "race" | "record" };
export type Prediction = { category: DistanceCategory; timeS: number; from: Reference };

/** Compétitions sur route et records Garmin d'un an au plus, sur une distance connue. */
export function references(all: StatActivity[], records: PersonalRecord[], today: string): Reference[] {
  const out: Reference[] = [];
  for (const r of raceRows(all)) {
    const category = distanceCategory(r.activity.distance_m, r.activity.family);
    if (category && r.timeS != null) out.push({ category, timeS: r.timeS, date: r.activity.date, source: "race" });
  }
  for (const r of records) {
    const category = CATEGORIES.find((c) => c === r.kind);
    if (category && r.date) out.push({ category, timeS: r.value, date: r.date, source: "record" });
  }
  return out.filter((r) => {
    const age = daysBetween(r.date, today);
    return r.timeS > 0 && age >= 0 && age <= MAX_AGE_DAYS;
  });
}

/** Temps prédit par distance, depuis la référence la plus récente (forme du moment) ; distances trop éloignées omises. */
export function predictions(refs: Reference[]): Prediction[] {
  const rank = (r: Reference) => (r.source === "race" ? 0 : 1);
  const from = [...refs].sort((a, b) => b.date.localeCompare(a.date) || rank(a) - rank(b))[0];
  if (!from) return [];
  return CATEGORIES.filter((c) => Math.abs(Math.log(CATEGORY_M[c] / CATEGORY_M[from.category])) <= Math.log(MAX_RATIO)).map(
    (category) => ({ category, timeS: from.timeS * (CATEGORY_M[category] / CATEGORY_M[from.category]) ** EXPONENT, from }),
  );
}
