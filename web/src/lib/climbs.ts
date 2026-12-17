import type { Climb, ClimbRef } from "./api";

/** Rayon d'une recherche : miroir de `CLIMBS_RADIUS_MIN_KM` et `CLIMBS_RADIUS_MAX_KM` (coach/parcours/models.py). */
export const RADIUS_MIN_KM = 2;
export const RADIUS_MAX_KM = 10;

export type ClimbFilters = { steep: boolean; long: boolean; high: boolean; carFree: boolean };
export const DEFAULT_FILTERS: ClimbFilters = { steep: false, long: false, high: true, carFree: true };

export type ClimbSort = "near" | "steep" | "long" | "high";
export const SORTS: { key: ClimbSort; label: string }[] = [
  { key: "near", label: "Les plus proches" },
  { key: "steep", label: "Les plus raides" },
  { key: "long", label: "Les plus longues" },
  { key: "high", label: "Le plus de D+" },
];

const steep = (c: Climb) => c.length_m >= 150 && c.length_m <= 400 && c.grade >= 0.08;
const long = (c: Climb) => c.length_m >= 1000;
const high = (c: Climb) => c.up_m >= 100;
const carFree = (c: Climb) => c.car_free_share >= 0.8;

const near = (a: Climb, b: Climb) => a.distance_km - b.distance_km;
const ORDER: Record<ClimbSort, (a: Climb, b: Climb) => number> = {
  near,
  steep: (a, b) => b.grade - a.grade || near(a, b),
  long: (a, b) => b.length_m - a.length_m || near(a, b),
  high: (a, b) => b.up_m - a.up_m || near(a, b),
};
/** Côtes montrées quand aucune ne répond aux filtres. */
const FALLBACK = 10;

/** Côtes à montrer : les types cochés s'ajoutent (aucun : tous), « Sans voiture » restreint.
 * Rien de ce type (`fallback`) : les plus gros D+ de toute la recherche. */
export function pickClimbs(all: Climb[], f: ClimbFilters, sort: ClimbSort): { climbs: Climb[]; fallback: boolean } {
  const any = !f.steep && !f.long && !f.high;
  const kept = all.filter(
    (c) => (any || (f.steep && steep(c)) || (f.long && long(c)) || (f.high && high(c))) && (!f.carFree || carFree(c)),
  );
  if (kept.length || !all.length) return { climbs: kept.sort(ORDER[sort]), fallback: false };
  return { climbs: [...all].sort(ORDER.high).slice(0, FALLBACK), fallback: true };
}

/** Nom montré de chaque côte : « Rue des Prés (2) » quand plusieurs s'appellent pareil, numérotées par distance. */
export function climbLabels(shown: Climb[]): Map<string, string> {
  const byName = new Map<string, Climb[]>();
  for (const c of [...shown].sort(near)) byName.set(c.name, [...(byName.get(c.name) ?? []), c]);
  const labels = new Map<string, string>();
  for (const [name, same] of byName) same.forEach((c, i) => labels.set(c.id, same.length > 1 ? `${name} (${i + 1})` : name));
  return labels;
}

/** Couleurs de la pente moyenne, de la plus douce à la plus raide. */
export const GRADE_BANDS: { from: number; label: string; color: string }[] = [
  { from: 0.04, label: "4-6 %", color: "#e9963f" },
  { from: 0.06, label: "6-9 %", color: "#d4481a" },
  { from: 0.09, label: "9-12 %", color: "#97240f" },
  { from: 0.12, label: "> 12 %", color: "#4d0d1c" },
];

export function gradeColor(grade: number): string {
  return ([...GRADE_BANDS].reverse().find((b) => grade >= b.from) ?? GRADE_BANDS[0]).color;
}

const fmtTenth = (km: number) => `${km.toLocaleString("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} km`;

/** « 350 m » sous le kilomètre, « 1,2 km » ensuite. */
export const fmtLength = (m: number): string => (m < 1000 ? `${Math.round(m)} m` : fmtTenth(m / 1000));
/** « 7,4 % ». */
export const fmtGrade = (grade: number): string =>
  `${(grade * 100).toLocaleString("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %`;

/** « 1,2 km · +123 m · à 1,8 km », sans coupure à l'intérieur d'un fait. */
export const climbFacts = (c: Climb): string =>
  [fmtLength(c.length_m), `+${c.up_m} m`, `à ${fmtTenth(c.distance_km)}`].map((x) => x.replaceAll(" ", "\u00a0")).join(" · ");

/** Points de la polyligne SVG d'un mini-profil, du bas (à gauche) au haut. */
export function miniProfile(c: Climb, width: number, height: number): string {
  if (!c.profile.length) return "";
  const total = c.profile[c.profile.length - 1].km || 1;
  const eles = c.profile.map((p) => p.ele_m);
  const low = Math.min(...eles);
  const span = Math.max(...eles) - low || 1;
  const round = (x: number) => Math.round(x * 10) / 10;
  return c.profile.map((p) => `${round((p.km / total) * width)},${round(height - ((p.ele_m - low) / span) * height)}`).join(" ");
}

/** Ce que le serveur attend pour retrouver la côte. */
export const climbRef = (c: Climb): ClimbRef => ({ bottom: c.bottom, top: c.top, length_m: c.length_m });
