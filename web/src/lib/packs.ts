import type { PackView } from "./api";

export const STATUS_LABEL: Record<PackView["status"], string> = {
  installed: "À jour",
  update: "Mise à jour",
  available: "Disponible",
  local: "Local · non publié",
  published: "Publié",
};

/** Identifiant de fichier à partir d'un nom de lieu : minuscules, sans accents, tirets, 40 caractères max. */
export function slugNom(lieu: string): string {
  return lieu
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40)
    .replace(/-+$/, "");
}

const fr = (n: number, d: number) => n.toFixed(d).replace(".", ",");

export function fmtTaille(octets: number): string {
  return `${fr(octets / 1_000_000, 1)} Mo`;
}

export function fmtCentre([lat, lon]: [number, number]): string {
  return `${fr(Math.abs(lat), 2)}° ${lat < 0 ? "S" : "N"} · ${fr(Math.abs(lon), 2)}° ${lon < 0 ? "O" : "E"}`;
}

/** Estimation proportionnelle à la surface (≈ 24 Mo pour 30 km de côté). */
export function tailleEstimee(coteKm: number): string {
  return `≈ ${Math.round(24 * (coteKm / 30) ** 2)} Mo`;
}

export function byTab(packs: PackView[]): { installes: PackView[]; disponibles: PackView[]; mesPacks: PackView[] } {
  return {
    installes: packs.filter((p) => p.status === "installed" || p.status === "update"),
    disponibles: packs.filter((p) => p.status === "available"),
    mesPacks: packs.filter((p) => p.status === "local" || p.status === "published"),
  };
}
