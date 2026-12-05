/** Calories actives (calories Garmin moins le métabolisme de base pendant la séance). */
import type { StatActivity } from "../api";
import { daysBetween, type Period } from "./filter";
import { fmtDay, fmtMonth, fmtNumber } from "./format";
import { GROUPS, groupOf, type Group, type groupSeries } from "./sports";

export type CalorieKpi = {
  key: "total" | "per_day" | "per_session" | "per_hour";
  value: number | null;
  delta: number | null;
};

const withKcal = (acts: StatActivity[]) => acts.filter((a) => a.active_calories != null);
const kcal = (acts: StatActivity[]) => acts.reduce((s, a) => s + (a.active_calories ?? 0), 0);

function totals(acts: StatActivity[], days: number): Record<CalorieKpi["key"], number | null> {
  const counted = withKcal(acts);
  const total = kcal(counted);
  const timed = counted.filter((a) => a.duration_s);
  const hours = timed.reduce((s, a) => s + a.duration_s!, 0) / 3600;
  return {
    total,
    per_day: total / days,
    per_session: counted.length > 0 ? total / counted.length : null,
    per_hour: hours > 0 ? kcal(timed) / hours : null,
  };
}

/** Chiffres clés ; la période précédente a la même durée. */
export function calorieKpis(current: StatActivity[], previous: StatActivity[] | null, p: Period): CalorieKpi[] {
  const days = daysBetween(p.from, p.to) + 1;
  const cur = totals(current, days);
  const prev = previous === null ? null : totals(previous, days);
  return (["total", "per_day", "per_session", "per_hour"] as const).map((key) => {
    const now = cur[key];
    const before = prev?.[key] ?? null;
    const delta = now === null || before === null || before === 0 ? null : (now - before) / before;
    return { key, value: now, delta };
  });
}

/** Calories et part (0..1) par groupe de sport, décroissantes ; groupes à 0 exclus. */
export function caloriesBySport(acts: StatActivity[]): { group: Group; kcal: number; share: number }[] {
  const by = new Map<Group, number>();
  for (const a of withKcal(acts)) by.set(groupOf(a), (by.get(groupOf(a)) ?? 0) + a.active_calories!);
  const total = [...by.values()].reduce((s, v) => s + v, 0);
  return GROUPS.filter((g) => (by.get(g) ?? 0) > 0)
    .map((group) => ({ group, kcal: by.get(group)!, share: by.get(group)! / total }))
    .sort((a, b) => b.kcal - a.kcal);
}

export const MIN_SESSIONS_PER_HOUR = 3;

/** Calories par heure de chaque groupe ayant au moins 3 séances avec calories et durée. */
export function caloriesPerHour(acts: StatActivity[]): { group: Group; perHour: number }[] {
  const by = new Map<Group, { kcal: number; secs: number; n: number }>();
  for (const a of withKcal(acts)) {
    if (!a.duration_s) continue;
    const row = by.get(groupOf(a)) ?? { kcal: 0, secs: 0, n: 0 };
    row.kcal += a.active_calories!;
    row.secs += a.duration_s;
    row.n += 1;
    by.set(groupOf(a), row);
  }
  return [...by.entries()]
    .filter(([, r]) => r.n >= MIN_SESSIONS_PER_HOUR)
    .map(([group, r]) => ({ group, perHour: r.kcal / (r.secs / 3600) }))
    .sort((a, b) => b.perHour - a.perHour);
}

export function topSessions(acts: StatActivity[], n: number): StatActivity[] {
  return withKcal(acts).sort((a, b) => b.active_calories! - a.active_calories! || b.date.localeCompare(a.date)).slice(0, n);
}

export function missingCalories(acts: StatActivity[]): number {
  return acts.length - withKcal(acts).length;
}

/** Semaine (ou mois) la plus dépensière, avec la part du crossfit s'il y en a. */
export function bestBucketText(s: ReturnType<typeof groupSeries>): string | null {
  const totals = s.labels.map((_, i) => s.series.reduce((sum, x) => sum + x.values[i], 0));
  const best = totals.reduce((bi, v, i) => (v > totals[bi] ? i : bi), 0);
  if (!(totals[best] > 0)) return null;
  const label = s.labels[best];
  const head = s.bucket === "week"
    ? `Ta semaine la plus active : celle du ${fmtDay(label, false)}`
    : `Ton mois le plus actif : ${fmtMonth(label)}`;
  const crossfit = s.series.find((x) => x.group === "crossfit")?.values[best] ?? 0;
  const part = crossfit > 0 ? `, dont ${Math.round((crossfit / totals[best]) * 100)} % en crossfit` : "";
  return `${head}, avec ${fmtNumber(Math.round(totals[best]))} kcal${part}.`;
}

/** Le crossfit comparé à la course, à durée égale ; à 10 % près : « autant ». */
export function perHourText(rows: { group: Group; perHour: number }[]): string | null {
  const crossfit = rows.find((r) => r.group === "crossfit");
  const running = rows.find((r) => r.group === "running");
  if (!crossfit || !running) return null;
  const ratio = crossfit.perHour / running.perHour;
  if (Math.abs(1 - ratio) <= 0.1) return "Une heure de crossfit dépense à peu près autant qu'une heure de course.";
  const diff = Math.round(Math.abs(1 - ratio) * 100);
  return `Une heure de crossfit dépense ${diff} % ${ratio < 1 ? "de moins" : "de plus"} qu'une heure de course.`;
}

/** Part en pourcentage ; une part non nulle qui s'arrondirait à 0 devient « < 1 % ». */
export function shareLabel(share: number): string {
  const pct = Math.round(share * 100);
  return pct === 0 && share > 0 ? "< 1 %" : `${pct} %`;
}
