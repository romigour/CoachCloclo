// Parcours généré depuis une séance : distance estimée de la séance, et « bon de commande »
// passé à la page Parcours (lu une seule fois à son ouverture).
import type { Session, Zones } from "./api";
import { sessionMeters } from "./weekVolume";

export type RoutePrefill = { distance_km: number; d_plus_m: number | null };

const PREFILL_KEY = "parcours.prefill";
/** Plage acceptée par le générateur de boucles. */
const MIN_KM = 3;
const MAX_KM = 60;

/**
 * Distance d'une séance de course en km, estimée comme le volume de la semaine
 * (`trail` : allure trail récente, s/km) ; au 0,5 km, bornée à 3–60.
 * Null pour le vélo, une séance sans rien à courir ou une étape incalculable.
 */
export function estimateDistanceKm(session: Session, zones: Zones | null, trail: number | null): number | null {
  if (session.sport === "bike") return null;
  const meters = sessionMeters(session, zones, trail);
  if (!meters) return null;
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
