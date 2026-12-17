/** Onglets de la page Parcours et leurs adresses. */
export type ParcoursTab = "creer" | "cotes";

export const PARCOURS_TABS: { key: ParcoursTab; label: string; hash: string }[] = [
  { key: "creer", label: "Créer un parcours", hash: "#/parcours" },
  { key: "cotes", label: "Découvrir les côtes", hash: "#/parcours/cotes" },
];

/** Onglet d'une adresse ; inconnue : Créer. */
export function parseParcoursTab(hash: string): ParcoursTab {
  return PARCOURS_TABS.find((t) => t.hash === hash)?.key ?? "creer";
}
