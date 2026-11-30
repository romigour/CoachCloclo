import type { JobState, LatLon } from "./api";

/** « 12,2 km » : toujours une décimale. */
export function fmtKm(km: number): string {
  return `${km.toLocaleString("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} km`;
}

/** Part de 0 à 1 en pourcentage entier : « 92 % ». */
export function fmtShare(share: number): string {
  return `${Math.round(share * 100)} %`;
}

export const STAGES: Record<NonNullable<JobState["stage"]>, string> = {
  zone: "Téléchargement de la zone…",
  graphe: "Construction du graphe…",
  recherche: "Recherche des parcours…",
};

/** Distance en mètres entre deux points (haversine). */
export function distanceM(a: [number, number], b: [number, number]): number {
  const R = 6371008.8;
  const rad = Math.PI / 180;
  const dLat = (b[0] - a[0]) * rad;
  const dLon = (b[1] - a[1]) * rad;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(h)));
}

/** Cap (degrés, 0 = nord, sens horaire) de `a` vers `b`. */
export function bearing(a: [number, number], b: [number, number]): number {
  const rad = Math.PI / 180;
  const y = Math.sin((b[1] - a[1]) * rad) * Math.cos(b[0] * rad);
  const x = Math.cos(a[0] * rad) * Math.sin(b[0] * rad) - Math.sin(a[0] * rad) * Math.cos(b[0] * rad) * Math.cos((b[1] - a[1]) * rad);
  return ((Math.atan2(y, x) / rad) + 360) % 360;
}

/** Point situé à `atM` mètres le long du tracé, avec le cap du tronçon ; `null` au-delà de la fin. */
export function pointAt(geometry: [number, number][], atM: number): { lat: number; lon: number; heading: number } | null {
  let done = 0;
  for (let i = 1; i < geometry.length; i++) {
    const a = geometry[i - 1];
    const b = geometry[i];
    const d = distanceM(a, b);
    if (d > 0 && done + d >= atM) {
      const t = (atM - done) / d;
      return { lat: a[0] + (b[0] - a[0]) * t, lon: a[1] + (b[1] - a[1]) * t, heading: bearing(a, b) };
    }
    done += d;
  }
  return null;
}

/** Bornes kilométriques (1, 2, 3… km) le long du tracé. */
export function kmMarks(geometry: [number, number][]): ({ km: number } & LatLon)[] {
  const marks: ({ km: number } & LatLon)[] = [];
  let done = 0;
  let next = 1000;
  for (let i = 1; i < geometry.length; i++) {
    const a = geometry[i - 1];
    const b = geometry[i];
    const d = distanceM(a, b);
    while (d > 0 && done + d >= next) {
      const t = (next - done) / d;
      marks.push({ km: next / 1000, lat: a[0] + (b[0] - a[0]) * t, lon: a[1] + (b[1] - a[1]) * t });
      next += 1000;
    }
    done += d;
  }
  return marks;
}
