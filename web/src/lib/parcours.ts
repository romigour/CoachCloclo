import type { CostClass, JobState, LatLon, PathSection, RouteProposal, RouteRequest, WaysLayer, WaysPayload } from "./api";

/** Couleur du tracé choisi : un orange qui ressort sur la forêt, l'eau et le bâti. */
export const ROUTE_COLOR = "#e2571e";

/** Couche des chemins : une couleur par classe de coût, dans l'ordre de la légende. */
export const PATH_CLASSES: { cls: CostClass; label: string; color: string; dash?: string }[] = [
  { cls: "car_free", label: "Sans voiture", color: "#1b7a3a" },
  { cls: "quasi_car_free", label: "Quasi sans voiture", color: "#7cc46a" },
  { cls: "small_road", label: "Petite route", color: "#e0b020" },
  { cls: "road", label: "Route", color: "#d0452f" },
  { cls: "major_road", label: "Grande route", color: "#7a1420" },
  { cls: "steps", label: "Escaliers", color: "#7a4bb5", dash: "2 4" },
];
/** Tronçons hors de la partie du graphe reliée au départ. */
export const UNLINKED_COLOR = "#a9adab";
/** Liseré des tronçons en forêt. */
export const FOREST_COLOR = "#2f6b3a";
export const FOREST_MIN_SHARE = 0.5;

const BY_CLASS = new Map(PATH_CLASSES.map((c) => [c.cls, c]));

/** Style d'un tronçon : couleur de sa classe (gris s'il n'est pas relié au départ), tirets, liseré forêt. */
export function pathStyle(s: PathSection): { color: string; dash?: string; forest: boolean } {
  const c = BY_CLASS.get(s.cls) ?? PATH_CLASSES[0];
  return { color: s.linked ? c.color : UNLINKED_COLOR, dash: c.dash, forest: s.forest_share >= FOREST_MIN_SHARE };
}

/** Couche des chemins reçue au format compact (voir `WaysPayload`). */
export function decodeWays(p: WaysPayload): WaysLayer {
  return {
    sections: p.sections.map(([cls, flags, forest, coords]) => {
      const geometry: [number, number][] = [];
      let lat = 0;
      let lon = 0;
      for (let i = 0; i + 1 < coords.length; i += 2) {
        lat += coords[i];
        lon += coords[i + 1];
        geometry.push([lat / 1e5, lon / 1e5]);
      }
      return {
        cls: p.classes[cls], linked: (flags & 1) !== 0, oneway: (flags & 2) !== 0, no_waypoint: (flags & 4) !== 0,
        forest_share: forest / 100, geometry,
      };
    }),
  };
}

/** Tronçons regroupés par style (une ligne multiple chacun, pour un rendu rapide) :
 * les liserés forêt d'abord, puis les traits, dans l'ordre d'apparition. */
export function groupPaths(sections: PathSection[]): { color: string; dash?: string; forest: boolean; lines: [number, number][][] }[] {
  const forest: [number, number][][] = [];
  const byStyle = new Map<string, { color: string; dash?: string; forest: boolean; lines: [number, number][][] }>();
  for (const s of sections) {
    const st = pathStyle(s);
    if (st.forest) forest.push(s.geometry);
    const key = `${st.color}|${st.dash ?? ""}`;
    let g = byStyle.get(key);
    if (!g) byStyle.set(key, (g = { color: st.color, dash: st.dash, forest: false, lines: [] }));
    g.lines.push(s.geometry);
  }
  return [...(forest.length ? [{ color: FOREST_COLOR, forest: true, lines: forest }] : []), ...byStyle.values()];
}

/** Épaisseur des tronçons selon le zoom : 1,5 px jusqu'à 12, 4 px à partir de 17, linéaire entre. */
export function pathWeight(zoom: number): number {
  const t = Math.min(Math.max((zoom - 12) / 5, 0), 1);
  return 1.5 + t * 2.5;
}

/** Étapes d'une génération, dans l'ordre : libellé une fois faite, et avant. */
export const STEPS: { key: NonNullable<JobState["stage"]>; done: string; todo: string }[] = [
  { key: "zone", done: "Zone téléchargée", todo: "Téléchargement de la zone" },
  { key: "graphe", done: "Graphe construit", todo: "Construction du graphe" },
  { key: "recherche", done: "Parcours trouvés", todo: "Recherche des parcours" },
];

/** Résumé d'une demande : « Boucle de 10 km » et « plat · sans voiture · par un point d'intérêt ». */
export function requestSummary(req: RouteRequest): { title: string; detail: string } {
  const title =
    req.kind === "loop" && req.distance_km != null
      ? `Boucle de ${req.distance_km.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} km`
      : "Aller simple";
  const e = req.elevation;
  const parts = [e.mode === "flat" ? "plat" : e.mode === "max" ? "dénivelé max" : `D+ ${e.d_plus_m ?? 0} m visés`];
  if (req.terrain.car_free) parts.push("sans voiture");
  if (req.terrain.forest) parts.push("forêt");
  if (req.kind === "loop" && req.pois) parts.push("par un point d'intérêt"); // ignoré en A→B
  return { title, detail: parts.join(" · ") };
}

/** Emprise chargée pour une boucle : miroir de `request_bbox` (coach/parcours/zone.py). */
export function loopZone(start: LatLon, distanceKm: number): [[number, number], [number, number]] {
  const KM_PER_DEG = (Math.PI / 180) * 6371.0088;
  const side = Math.min(Math.max(distanceKm / 2, 6), 30);
  const dlat = side / 2 / KM_PER_DEG;
  const dlon = side / 2 / (KM_PER_DEG * Math.cos((start.lat * Math.PI) / 180));
  return [
    [start.lat - dlat, start.lon - dlon],
    [start.lat + dlat, start.lon + dlon],
  ];
}

/** « 12,2 km » : toujours une décimale. */
export function fmtKm(km: number): string {
  return `${km.toLocaleString("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} km`;
}

/** « 5,8 » : une décimale, virgule française. */
const fmtDec = (x: number): string => x.toLocaleString("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

/** Titre d'une fiche : « Boucle · <objectif> », sinon « 12,2 km · D+ 85 m ». */
export function proposalTitle(p: RouteProposal): string {
  return p.objective ? `Boucle · ${p.objective.name}` : `${fmtKm(p.distance_km)} · D+ ${p.d_plus_m} m`;
}

/** « au bord de l'eau 3,1 km · parcs 2,4 km » : km = part × distance, au dixième ; segment nul omis. */
export function natureLine(p: RouteProposal): string {
  const parts: string[] = [];
  for (const [label, share] of [["au bord de l'eau", p.water_share], ["parcs", p.park_share]] as const) {
    const km = Math.round(share * p.distance_km * 10) / 10;
    if (km > 0) parts.push(`${label} ${fmtKm(km)}`);
  }
  return parts.join(" · ");
}

/** « Montée de Chemin d'Abron faite 2 fois » ; le nom peut aussi être « Près de <voie> » ou « Côte de N m ». */
export function repeatLine(p: RouteProposal): string {
  const climb = (name: string) =>
    name.startsWith("Côte de ") ? name : name.startsWith("Près de ") ? `Montée p${name.slice(1)}` : `Montée de ${name}`;
  return (p.repeated_climbs ?? []).map((x) => `${climb(x.name)} faite ${x.times} fois`).join(" · ");
}

/** « ★ Château (km 5,8) · Belvédère (km 8,2) » : l'objectif d'abord, puis les autres dans l'ordre du tracé. */
export function poiLine(p: RouteProposal): string {
  const pois = p.pois ?? [];
  const ordered = [...pois.filter((x) => x.objective), ...pois.filter((x) => !x.objective)];
  return ordered.map((x) => `${x.objective ? "★ " : ""}${x.name} (km ${fmtDec(x.km)})`).join(" · ");
}

export type PoiMarker = { lat: number; lon: number; title: string; objective: boolean; category: string };

/** Marqueurs des points d'intérêt d'une proposition (aucun sans proposition). */
export function poiMarkers(p: RouteProposal | undefined): PoiMarker[] {
  return (p?.pois ?? []).map((x) => ({
    lat: x.lat, lon: x.lon, title: `${x.name} · ${x.label} · km ${fmtDec(x.km)}`, objective: x.objective, category: x.category,
  }));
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

/** Point d'une ligne plane (pixels) le plus proche de `p` : segment `seg`, position `t` (0 à 1) sur ce segment, distance. */
export function nearestOnLine(line: [number, number][], p: [number, number]): { dist: number; seg: number; t: number } | null {
  let best: { dist: number; seg: number; t: number } | null = null;
  for (let i = 1; i < line.length; i++) {
    const [ax, ay] = line[i - 1];
    const dx = line[i][0] - ax;
    const dy = line[i][1] - ay;
    const len2 = dx * dx + dy * dy;
    const t = len2 > 0 ? Math.min(1, Math.max(0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / len2)) : 0;
    const dist = Math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy));
    if (!best || dist < best.dist) best = { dist, seg: i - 1, t };
  }
  return best;
}

/** Distance (m) parcourue le long du tracé jusqu'à la position `t` du segment `seg`. */
export function alongM(geometry: [number, number][], seg: number, t: number): number {
  let done = 0;
  for (let i = 1; i <= seg; i++) done += distanceM(geometry[i - 1], geometry[i]);
  return seg + 1 < geometry.length ? done + t * distanceM(geometry[seg], geometry[seg + 1]) : done;
}

/** Longueur totale (m) du tracé. */
export function lengthM(geometry: [number, number][]): number {
  return alongM(geometry, geometry.length - 1, 0);
}

/** Km du profil → mètres le long du tracé, en proportion (les deux longueurs diffèrent un peu). */
export function profileKmToM(km: number, profileTotalKm: number, geometryM: number): number {
  if (profileTotalKm <= 0) return 0;
  return Math.min(geometryM, Math.max(0, (km / profileTotalKm) * geometryM));
}

/** Mètres le long du tracé → km du profil, en proportion. */
export function mToProfileKm(m: number, geometryM: number, profileTotalKm: number): number {
  if (geometryM <= 0) return 0;
  return Math.min(profileTotalKm, Math.max(0, (m / geometryM) * profileTotalKm));
}
