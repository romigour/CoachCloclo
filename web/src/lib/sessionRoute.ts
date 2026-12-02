// Parcours généré depuis une séance : distance estimée de la séance, et « bon de commande »
// passé à la page Parcours (lu une seule fois à son ouverture).
import type { Step, StepGroup, Zones } from "./api";

export type RoutePrefill = { distance_km: number; d_plus_m: number | null };

const PREFILL_KEY = "parcours.prefill";
/** Plage acceptée par le générateur de boucles. */
const MIN_KM = 3;
const MAX_KM = 60;

/** Mètres d'une étape : sa distance, ou sa durée à l'allure du milieu de sa zone ; null si inconnue. */
function stepMeters(step: Step, zones: Zones | null): number | null {
  if (step.distance_m != null) return step.distance_m;
  if (step.duration_s == null || !step.zone) return null;
  const pace = zones?.pace?.[step.zone];
  if (!pace) return null;
  return (step.duration_s / ((pace[0] + pace[1]) / 2)) * 1000;
}

/** Distance de la séance en km (au 0,5 km, bornée à 3–60), ou null si une étape n'est pas chiffrable. */
export function estimateDistanceKm(steps: (Step | StepGroup)[], zones: Zones | null): number | null {
  if (!steps.length) return null;
  let meters = 0;
  for (const item of steps) {
    const [inner, times] = "repeat" in item ? [item.steps, item.repeat] : [[item], 1];
    for (const step of inner) {
      const m = stepMeters(step, zones);
      if (m == null) return null;
      meters += m * times;
    }
  }
  const km = Math.round((meters / 1000) * 2) / 2;
  return Math.min(MAX_KM, Math.max(MIN_KM, km));
}

export function savePrefill(p: RoutePrefill): void {
  try {
    sessionStorage.setItem(PREFILL_KEY, JSON.stringify(p));
  } catch {
    // stockage indisponible : la page Parcours s'ouvrira avec ses réglages habituels
  }
}

/** Lit puis efface le bon de commande ; null s'il est absent ou illisible. */
export function takePrefill(): RoutePrefill | null {
  try {
    const raw = sessionStorage.getItem(PREFILL_KEY);
    sessionStorage.removeItem(PREFILL_KEY);
    const p = JSON.parse(raw ?? "null");
    return p && typeof p.distance_km === "number" ? { distance_km: p.distance_km, d_plus_m: p.d_plus_m ?? null } : null;
  } catch {
    return null;
  }
}
