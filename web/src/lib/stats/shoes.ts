/** Usure des chaussures : seuil, niveau d'alerte, rythme récent, date estimée de changement et textes. */
import type { Shoe } from "../api";
import { addDays } from "../dates";
import { fmtNumber } from "./format";

/** Seuil d'usure quand Garmin n'en donne pas (en mètres). */
export const DEFAULT_MAX_M = 700_000;
const WARN_RATIO = 0.9; // alerte « bientôt » à 90 % du seuil
const WINDOW_DAYS = 56; // rythme sur les 8 dernières semaines
const MIN_WINDOW_DAYS = 14; // jamais sur moins de deux semaines (paire neuve)
const MIN_RECENT_RUNS = 3; // date estimée seulement avec 3 sorties dans la fenêtre
const NEAR_DAYS = 56; // en deçà, une date ; au-delà, des mois
const DAYS_PER_MONTH = 30.44;

export type Level = 0 | 1 | 2;
export type Estimate =
  | { kind: "date"; date: string } // ISO, moins de 56 jours devant
  | { kind: "months"; months: number }
  | { kind: "over"; overKm: number }
  | { kind: "few" } // moins de 3 sorties dans la fenêtre
  | { kind: "idle" }; // aucune sortie dans les 56 derniers jours
export type ShoeState = {
  thresholdM: number;
  defaultThreshold: boolean;
  ratio: number;
  level: Level;
  rateKmWeek: number | null;
  runs: number;
  estimate: Estimate;
};

const DAY_MONTH = new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "long", timeZone: "UTC" });

const dayMonth = (iso: string) => DAY_MONTH.format(new Date(`${iso}T00:00:00Z`));
const km = (m: number) => fmtNumber(Math.round(m / 1000));
/** Jours de `from` à `to` (positif si `to` est après). */
const daysBetween = (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / 86_400_000);

export function shoeState(shoe: Shoe, today: string): ShoeState {
  const custom = shoe.max_distance_m !== null && shoe.max_distance_m > 0;
  const thresholdM = custom ? shoe.max_distance_m! : DEFAULT_MAX_M;
  const ratio = shoe.distance_m / thresholdM;
  const level: Level = ratio >= 1 ? 2 : ratio >= WARN_RATIO ? 1 : 0;

  const last56 = addDays(today, -(WINDOW_DAYS - 1));
  const firstUse = shoe.first_use ?? shoe.activities[0]?.date ?? today;
  const start = firstUse > last56 ? firstUse : last56;
  const windowDays = Math.max(MIN_WINDOW_DAYS, daysBetween(start, today) + 1);
  const recent = shoe.activities.filter((a) => a.date >= start && a.date <= today);
  const recentKm = recent.reduce((sum, a) => sum + a.distance_m, 0) / 1000;
  const rateKmWeek = recent.length > 0 ? (recentKm / windowDays) * 7 : null;
  const used56 = shoe.activities.some((a) => a.date >= last56 && a.date <= today);

  let estimate: Estimate;
  if (level === 2) estimate = { kind: "over", overKm: Math.round((shoe.distance_m - thresholdM) / 1000) };
  else if (!used56 || rateKmWeek === null || rateKmWeek <= 0) estimate = { kind: "idle" };
  else if (recent.length < MIN_RECENT_RUNS) estimate = { kind: "few" };
  else {
    const days = Math.round(((thresholdM - shoe.distance_m) / 1000 / rateKmWeek) * 7);
    estimate = days < NEAR_DAYS
      ? { kind: "date", date: addDays(today, days) }
      : { kind: "months", months: Math.max(2, Math.round(days / DAYS_PER_MONTH)) };
  }
  return { thresholdM, defaultThreshold: !custom, ratio, level, rateKmWeek, runs: shoe.activities.length, estimate };
}

export function estimateText(e: Estimate): string {
  switch (e.kind) {
    case "date":
      return `À changer vers le ${dayMonth(e.date)}`;
    case "months":
      return `Encore ~${e.months} mois à ce rythme`;
    case "over":
      return `Seuil dépassé de ${fmtNumber(e.overKm)} km`;
    case "few":
      return "Pas assez de sorties récentes";
    case "idle":
      return "Pas utilisée récemment";
  }
}

/** Niveau masqué, s'il vaut encore : un seuil changé dans Garmin depuis le masquage l'annule. */
function hiddenLevel(shoe: Shoe): number {
  return shoe.alert_hidden_max_m === shoe.max_distance_m ? shoe.alert_hidden_level : 0;
}

/** Paires actives en alerte non masquée, de la plus usée à la moins usée. */
export function visibleAlerts(shoes: Shoe[], today: string): { shoe: Shoe; state: ShoeState }[] {
  return shoes
    .filter((shoe) => shoe.status === "active")
    .map((shoe) => ({ shoe, state: shoeState(shoe, today) }))
    .filter(({ shoe, state }) => state.level > hiddenLevel(shoe))
    .sort((a, b) => b.state.ratio - a.state.ratio);
}

export function alertText(shoe: Shoe, state: ShoeState): string {
  const figures = `${km(shoe.distance_m)} / ${km(state.thresholdM)} km`;
  if (state.level === 2) {
    return `Tes ${shoe.name} ont dépassé leur seuil : ${figures}. Pense à les changer, puis à les retirer dans Garmin Connect.`;
  }
  const e = state.estimate;
  const next =
    e.kind === "date" ? ` À ce rythme, à changer vers le ${dayMonth(e.date)}.`
    : e.kind === "months" ? ` À ce rythme, encore ~${e.months} mois.`
    : "";
  return `Tes ${shoe.name} : ${figures}.${next}`;
}

/** Durée de vie (mois) d'une paire : de sa première utilisation à sa dernière activité. */
export function lifetimeMonths(shoe: Shoe): number | null {
  const last = shoe.activities.at(-1)?.date;
  const first = shoe.first_use ?? shoe.activities[0]?.date;
  if (!last || !first) return null;
  return Math.round(daysBetween(first, last) / DAYS_PER_MONTH);
}

/** Phrase d'interprétation de l'onglet, sur la paire active la plus usée. */
export function shoesInsight(active: { shoe: Shoe; state: ShoeState }[]): string | null {
  if (active.length === 0) return null;
  const top = active.reduce((a, b) => (b.state.ratio > a.state.ratio ? b : a));
  const { name } = top.shoe;
  if (top.state.level === 2) return `Tes ${name} ont dépassé leur seuil : pense à les changer.`;
  if (top.state.level === 1) {
    const e = top.state.estimate;
    return e.kind === "date"
      ? `Tes ${name} arrivent en fin de vie : à changer vers le ${dayMonth(e.date)}.`
      : `Tes ${name} arrivent en fin de vie.`;
  }
  return "Aucune paire n'approche de son seuil.";
}
