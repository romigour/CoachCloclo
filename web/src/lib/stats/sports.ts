/** Autres sports que la course : crossfit à part, puis renfo, vélo, natation, marche. */
import type { StatActivity } from "../api";
import { addDays, daysBetween, mondayOf, type Period } from "./filter";
import { split, type Split } from "./intensity";
import { MIN_ZONE_COVERAGE } from "./running";
import { bucketFor, nextMonth, type Bucket } from "./volume";

export type SportKind = "crossfit" | "strength" | "bike" | "swim" | "walk" | "other";
/** Groupe d'une activité, course comprise (page Calories). */
export type Group = "running" | SportKind;

export const KINDS: SportKind[] = ["crossfit", "strength", "bike", "swim", "walk", "other"];
export const GROUPS: Group[] = ["running", ...KINDS];

export const GROUP_LABEL: Record<Group, string> = {
  running: "Course & trail",
  crossfit: "Crossfit",
  strength: "Renfo / yoga",
  bike: "Vélo",
  swim: "Natation",
  walk: "Marche",
  other: "Autre",
};

/** Variable CSS de la couleur d'un groupe (app.css). */
export const GROUP_VAR: Record<Group, string> = {
  running: "--fam-run",
  crossfit: "--sport-crossfit",
  strength: "--fam-strength",
  bike: "--fam-bike",
  swim: "--fam-swim",
  walk: "--fam-walk",
  other: "--fam-other",
};

/** Garmin n'a pas de type crossfit : cardio en salle, HIIT, ou un nom qui le dit. */
const CROSSFIT_TYPES = new Set(["indoor_cardio", "hiit"]);
const CROSSFIT_NAME = /crossfit|\bwod\b/i;

export function kindOf(a: StatActivity): SportKind | null {
  if (a.family === "run" || a.family === "trail") return null;
  if (CROSSFIT_TYPES.has(a.type_key) || CROSSFIT_NAME.test(a.name ?? "")) return "crossfit";
  return a.family;
}

export function groupOf(a: StatActivity): Group {
  return kindOf(a) ?? "running";
}

export function otherSports(acts: StatActivity[]): StatActivity[] {
  return acts.filter((a) => kindOf(a) !== null);
}

const hours = (acts: StatActivity[]) => acts.reduce((s, a) => s + (a.duration_s ?? 0), 0) / 3600;

/** FC moyenne pondérée par la durée ; null sans séance avec FC et durée. */
function weightedHr(acts: StatActivity[]): number | null {
  let secs = 0;
  let sum = 0;
  for (const a of acts) {
    if (a.avg_hr == null || !a.duration_s) continue;
    secs += a.duration_s;
    sum += a.avg_hr * a.duration_s;
  }
  return secs > 0 ? sum / secs : null;
}

export type SportKpi = {
  key: "crossfit" | "hours" | "per_week" | "crossfit_hr";
  value: number | null;
  delta: number | null;
};

function sportTotals(acts: StatActivity[], days: number): Record<SportKpi["key"], number | null> {
  const others = otherSports(acts);
  const crossfit = others.filter((a) => kindOf(a) === "crossfit");
  return {
    crossfit: crossfit.length,
    hours: hours(others),
    per_week: others.length / (days / 7),
    crossfit_hr: weightedHr(crossfit),
  };
}

/** Chiffres clés hors course ; la période précédente a la même durée. */
export function sportKpis(current: StatActivity[], previous: StatActivity[] | null, p: Period): SportKpi[] {
  const days = daysBetween(p.from, p.to) + 1;
  const cur = sportTotals(current, days);
  const prev = previous === null ? null : sportTotals(previous, days);
  return (["crossfit", "hours", "per_week", "crossfit_hr"] as const).map((key) => {
    const now = cur[key];
    const before = prev?.[key] ?? null;
    const delta = now === null || before === null || before === 0 ? null : (now - before) / before;
    return { key, value: now, delta };
  });
}

/** Valeur cumulée par semaine (ou mois, au-delà de 6 mois) et par groupe ; groupes vides omis. */
export function groupSeries(
  acts: StatActivity[],
  p: Period,
  valueOf: (a: StatActivity) => number,
): { bucket: Bucket; labels: string[]; series: { group: Group; values: number[] }[] } {
  const bucket = bucketFor(p);
  const key = (iso: string) => (bucket === "week" ? mondayOf(iso) : iso.slice(0, 7));
  const labels: string[] = [];
  if (bucket === "week") {
    for (let w = mondayOf(p.from); w <= p.to; w = addDays(w, 7)) labels.push(w);
  } else {
    for (let m = p.from.slice(0, 7); m <= p.to.slice(0, 7); m = nextMonth(m)) labels.push(m);
  }
  const index = new Map(labels.map((l, i) => [l, i]));
  const byGroup = new Map<Group, number[]>();
  for (const a of acts) {
    if (a.date < p.from || a.date > p.to) continue;
    const i = index.get(key(a.date));
    if (i === undefined) continue;
    const g = groupOf(a);
    const values = byGroup.get(g) ?? new Array<number>(labels.length).fill(0);
    values[i] += valueOf(a);
    byGroup.set(g, values);
  }
  const series = GROUPS.filter((g) => byGroup.get(g)?.some((v) => v > 0)).map((group) => ({ group, values: byGroup.get(group)! }));
  return { bucket, labels, series };
}

/** Heures et séances par sport hors course, décroissantes. */
export function sportSplit(acts: StatActivity[]): { kind: SportKind; hours: number; sessions: number }[] {
  const out = new Map<SportKind, { kind: SportKind; hours: number; sessions: number }>();
  for (const a of acts) {
    const kind = kindOf(a);
    if (!kind) continue;
    const row = out.get(kind) ?? { kind, hours: 0, sessions: 0 };
    row.hours += (a.duration_s ?? 0) / 3600;
    row.sessions += 1;
    out.set(kind, row);
  }
  return [...out.values()].sort((a, b) => b.hours - a.hours);
}

/** Zones FC du crossfit (si au moins la moitié des séances les ont), FC moyenne et max moyenne. */
export function crossfitIntensity(acts: StatActivity[]): {
  sessions: number;
  split: Split | null;
  avgHr: number | null;
  maxHr: number | null;
} {
  const crossfit = acts.filter((a) => kindOf(a) === "crossfit");
  const withZones = crossfit.filter((a) => a.hr_zones_s != null);
  let zones: Split | null = null;
  if (crossfit.length > 0 && withZones.length / crossfit.length >= MIN_ZONE_COVERAGE) {
    const total = [0, 0, 0, 0, 0];
    for (const a of withZones) a.hr_zones_s!.forEach((s, i) => { if (i < 5) total[i] += s ?? 0; });
    zones = split(total);
  }
  const maxes = crossfit.map((a) => a.max_hr).filter((v): v is number => v != null);
  return {
    sessions: crossfit.length,
    split: zones,
    avgHr: weightedHr(crossfit),
    maxHr: maxes.length > 0 ? maxes.reduce((s, v) => s + v, 0) / maxes.length : null,
  };
}

/** Séances par jour de la semaine, lundi d'abord. */
export function weekdayCounts(acts: StatActivity[]): number[] {
  const counts = [0, 0, 0, 0, 0, 0, 0];
  for (const a of acts) counts[daysBetween(mondayOf(a.date), a.date)] += 1;
  return counts;
}

export function recentSessions(acts: StatActivity[], n: number): StatActivity[] {
  return [...acts].sort((a, b) => (b.start ?? b.date).localeCompare(a.start ?? a.date) || b.id - a.id).slice(0, n);
}

const DAY_NAMES = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"];
export const DAY_SHORT = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];

export function crossfitShareText(rows: { kind: SportKind; hours: number; sessions?: number }[]): string | null {
  const total = rows.reduce((s, r) => s + r.hours, 0);
  const crossfit = rows.find((r) => r.kind === "crossfit");
  if (!crossfit || total === 0) return null;
  return `Le crossfit fait ${Math.round((crossfit.hours / total) * 100)} % de tes heures hors course.`;
}

/** Deux jours qui rassemblent au moins la moitié des séances (6 séances au moins). */
export function weekdayText(counts: number[]): string | null {
  const total = counts.reduce((s, c) => s + c, 0);
  if (total < 6) return null;
  const [a, b] = counts.map((c, i) => ({ c, i })).sort((x, y) => y.c - x.c || x.i - y.i);
  if (a.c + b.c < total / 2) return null;
  const [first, second] = [a.i, b.i].sort((x, y) => x - y);
  return `Tu t'entraînes surtout le ${DAY_NAMES[first]} et le ${DAY_NAMES[second]}.`;
}

export function intensityText(s: Split | null): string | null {
  if (!s) return null;
  if (s.hard >= 0.5) {
    return "Ton crossfit est surtout en zone haute (Z4-5) : prévois une journée légère avant une séance de qualité en course.";
  }
  if (s.easy >= 0.5) return "Ton crossfit reste surtout en zone facile (Z1-2).";
  return "Ton crossfit mélange les intensités, sans zone dominante.";
}
