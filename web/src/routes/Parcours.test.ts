import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { JobState, RoutePoi, RouteProposal, WaysPayload } from "../lib/api";
import { distanceM } from "../lib/parcours";

vi.mock("../components/parcours/RouteMap.svelte", () => import("../test/RouteMapStub.svelte"));
vi.mock("../components/stats/EChart.svelte", () => import("../test/EChartStub.svelte"));

import Parcours from "./Parcours.svelte";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function prop(id: string, over: Partial<RouteProposal> = {}): RouteProposal {
  return {
    id, name: `Boucle 12,2 km · D+ 158 m (${id})`, distance_km: 12.2, d_plus_m: 158, d_minus_m: 158, car_free_share: 0.92, reused_share: 0.03, forest_share: 0.4,
    conforming: true, issues: [], objective: null, pois: [], water_share: 0, park_share: 0,
    geometry: [[48.84, 2.43], [48.85, 2.44], [48.84, 2.43]],
    profile: [{ km: 0, ele_m: 50 }, { km: 6, ele_m: 90 }, { km: 12.2, ele_m: 50 }],
    ...over,
  };
}

const running = (stage: JobState["stage"], detail: string | null = null): JobState => ({
  id: "j1", status: "running", stage, detail, error: null, result: null, ways: false,
});
const done = (proposals: RouteProposal[], message: string | null = null, notice: string | null = null): JobState => ({
  id: "j1", status: "done", stage: null, detail: null, error: null, result: { proposals, message, notice }, ways: false,
});

const WAYS: WaysPayload = {
  classes: ["car_free", "quasi_car_free", "small_road", "road", "major_road", "steps"],
  sections: [
    [0, 1, 80, [4884000, 243000, 1000, 0]],
    [3, 0, 0, [4885000, 243000, 0, 1000]],
  ],
};
const withWays = (s: JobState): JobState => ({ ...s, ways: true });

/** Réponses successives de GET /api/parcours/jobs/j1 (la dernière est répétée) ; un nombre = statut d'erreur HTTP. */
let states: (JobState | number)[] = [];
/** Retient les réponses de GET /api/parcours/jobs/j1 tant qu'elle n'est pas résolue. */
let stateGate: Promise<unknown> | null = null;
let geocode: (q: string) => Response = () => json([]);
let startReply: () => Response = () => json({ id: "j1" }, 202);
/** Réponse de POST …/garmin ; `garminGate` la retient tant qu'elle n'est pas résolue. */
let garminReply: () => Response = () => json({ course_id: 8000 });
let garminGate: Promise<unknown> | null = null;
/** Réponse de GET /api/parcours/jobs/j1/ways. */
let waysReply: () => Response = () => json(WAYS);
const calls: { url: string; method: string; body: unknown }[] = [];

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  sessionStorage.clear();
  calls.length = 0;
  states = [done([prop("p1"), prop("p2"), prop("p3")])];
  geocode = () => json([]);
  startReply = () => json({ id: "j1" }, 202);
  stateGate = null;
  garminReply = () => json({ course_id: 8000 });
  garminGate = null;
  waysReply = () => json(WAYS);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url === "/api/parcours/jobs" && method === "POST") return startReply();
    if (url === "/api/parcours/jobs/j1") {
      await stateGate;
      const next = states.length > 1 ? states.shift()! : states[0];
      if (typeof next === "number") {
        const detail = next === 404 ? "Génération introuvable" : "Erreur serveur";
        return json({ code: next === 404 ? "not_found" : "server", detail }, next);
      }
      return json(next);
    }
    if (url.startsWith("/api/parcours/geocode")) return geocode(new URL(url, "http://x").searchParams.get("q") ?? "");
    if (url.endsWith("/garmin") && method === "POST") {
      await garminGate;
      return garminReply();
    }
    if (url === "/api/parcours/jobs/j1/ways") return waysReply();
    if (url === "/api/parcours/cache" && method === "DELETE") return json({ status: "cleared" });
    return json({}, 404);
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const flush = () => vi.advanceTimersByTimeAsync(0);
const map = () => screen.getByTestId("route-map");
const clickMap = (lat: number, lon: number) => fireEvent(map(), new CustomEvent("mapclick", { detail: { lat, lon, x: 100, y: 80 } }));
/** Clic sur la carte puis choix dans le menu. */
async function clickAndChoose(lat: number, lon: number, action: string | RegExp) {
  await clickMap(lat, lon);
  await fireEvent.click(screen.getByRole("menuitem", { name: action }));
}
const menu = () => screen.queryByRole("menu");
const lastBody = (url: string) => calls.filter((c) => c.url === url && c.method !== "GET").at(-1)?.body;
const stateCalls = () => calls.filter((c) => c.url === "/api/parcours/jobs/j1").length;
const GENERATE = /^Générer \d propositions$/;
const generateButton = () => screen.getByRole("button", { name: GENERATE });
/** Pendant le calcul, le formulaire laisse place à la progression : plus de bouton Générer. */
const noGenerate = () => expect(screen.queryByRole("button", { name: GENERATE })).toBeNull();
const cards = () => screen.queryAllByRole("button", { name: /Proposition \d/ });

async function generate() {
  await clickMap(48.84, 2.43);
  await fireEvent.input(screen.getByLabelText(/Distance/), { target: { value: "12" } });
  await fireEvent.click(generateButton());
  await flush();
}

test("génère : envoie la requête attendue", async () => {
  render(Parcours);
  await generate();
  expect(lastBody("/api/parcours/jobs")).toEqual({
    kind: "loop", start: { lat: 48.84, lon: 2.43 }, distance_km: 12,
    elevation: { mode: "flat" }, terrain: { car_free: true, forest: false }, count: 5, pois: true,
  });
});

test("points d'intérêt : cochés par défaut, décochés et mémorisés", async () => {
  const first = render(Parcours);
  const pois = screen.getByLabelText("Passer par un point d'intérêt");
  expect(pois).toBeChecked();
  expect(pois).toHaveAttribute("role", "switch");
  expect(screen.getByText("Un belvédère, un château, une cascade… à aller voir")).toBeInTheDocument();
  await fireEvent.click(pois);
  expect(localStorage.getItem("parcours.pois")).toBe("0");
  await generate();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({ kind: "loop", pois: false });
  first.unmount();
  render(Parcours);
  expect(screen.getByLabelText("Passer par un point d'intérêt")).not.toBeChecked();
});

test("aller simple : pas de case points d'intérêt, requête pois: false", async () => {
  render(Parcours);
  await fireEvent.click(screen.getByLabelText("Aller simple"));
  expect(screen.queryByLabelText("Passer par un point d'intérêt")).toBeNull();
  await clickMap(48.84, 2.43);
  await clickMap(48.86, 2.47);
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({ kind: "a_to_b", pois: false });
});

test("avis du résultat affiché au-dessus des fiches", async () => {
  states = [done([prop("p1")], null, "Aucun point d'intérêt à portée de cette distance")];
  render(Parcours);
  await generate();
  const notice = screen.getByText("Aucun point d'intérêt à portée de cette distance");
  expect(notice).toHaveClass("notice");
  expect(notice.compareDocumentPosition(cards()[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("D+ hors d'atteinte : avis et montée refaite visibles", async () => {
  const twice = { ...prop("p1"), repeated_climbs: [{ name: "Chemin d'Abron", times: 2 }] };
  states = [done([twice, prop("p2")], null, "800 m visés : 640 m au mieux depuis ce départ")];
  render(Parcours);
  await generate();
  const notice = screen.getByText("800 m visés : 640 m au mieux depuis ce départ");
  expect(notice.compareDocumentPosition(cards()[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(cards()[0]).toHaveTextContent("Montée de Chemin d'Abron faite 2 fois");
  expect(cards()[1]).not.toHaveTextContent("faite 2 fois");
});

test("sans avis : aucun paragraphe d'avis", async () => {
  render(Parcours);
  await generate();
  expect(document.querySelector("p.notice")).toBeNull();
});

const chateau: RoutePoi = { name: "Château de Fléville", category: "castle", label: "Château", lat: 48.6, lon: 6.2, km: 5.8, objective: true };
const belvedere: RoutePoi = { name: "Belvédère", category: "viewpoint", label: "Point de vue", lat: 48.7, lon: 6.3, km: 8.2, objective: false };

test("fiche : objectif en titre, ligne nature et points d'intérêt", async () => {
  states = [done([prop("p1", { objective: chateau, pois: [chateau, belvedere], water_share: 0.254 })])];
  render(Parcours);
  await generate();
  const card = cards()[0];
  expect(within(card).getByText("Boucle · Château de Fléville")).toBeInTheDocument();
  expect(within(card).getByText("12,2 km · D+ 158 m")).toBeInTheDocument();
  expect(within(card).getByText("au bord de l'eau 3,1 km")).toBeInTheDocument();
  expect(within(card).getByText("★ Château de Fléville (km 5,8) · Belvédère (km 8,2)")).toBeInTheDocument();
  expect(within(card).queryByText("sans objectif")).toBeNull();
});

test("fiche : mention sans objectif seulement si l'option est cochée", async () => {
  render(Parcours);
  await generate();
  expect(within(cards()[0]).getByText("sans objectif")).toBeInTheDocument();
  expect(within(cards()[0]).getByText("12,2 km · D+ 158 m")).toBeInTheDocument();
});

test("fiche : option décochée, aucune mention ni point", async () => {
  render(Parcours);
  await fireEvent.click(screen.getByLabelText("Passer par un point d'intérêt"));
  await generate();
  expect(screen.queryByText("sans objectif")).toBeNull();
});

test("D+ cible, forêt, sans voiture décoché : requête envoyée", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  await fireEvent.click(screen.getByLabelText("Cible"));
  await fireEvent.input(screen.getByLabelText(/D\+ visé/), { target: { value: "300" } });
  await fireEvent.click(screen.getByLabelText("Sans voiture"));
  await fireEvent.click(screen.getByLabelText("Forêt de préférence"));
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({
    elevation: { mode: "target", d_plus_m: 300 }, terrain: { car_free: false, forest: true },
  });
});

test("Générer désactivé sans départ ou avec une distance hors 3–60 km", async () => {
  render(Parcours);
  expect(generateButton()).toBeDisabled();
  await clickMap(48.84, 2.43);
  expect(generateButton()).toBeEnabled();
  const distance = screen.getByLabelText(/Distance/);
  expect(distance).toHaveAttribute("min", "3");
  expect(distance).toHaveAttribute("max", "60");
  await fireEvent.input(distance, { target: { value: "61" } });
  expect(generateButton()).toBeDisabled();
  await fireEvent.input(distance, { target: { value: "2" } });
  expect(generateButton()).toBeDisabled();
});

test("aller simple : distance masquée, second clic = arrivée, requête sans distance", async () => {
  render(Parcours);
  await fireEvent.click(screen.getByLabelText("Aller simple"));
  expect(screen.queryByLabelText(/Distance/)).toBeNull();
  await clickMap(48.84, 2.43);
  expect(generateButton()).toBeDisabled(); // arrivée manquante
  await clickMap(48.86, 2.47);
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.84, lon: 2.43 }));
  expect(map().dataset.end).toBe(JSON.stringify({ lat: 48.86, lon: 2.47 }));
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({
    kind: "a_to_b", start: { lat: 48.84, lon: 2.43 }, end: { lat: 48.86, lon: 2.47 }, distance_km: null, count: 3,
  });
  await fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
  await fireEvent.click(screen.getByRole("button", { name: "Effacer les points" }));
  expect(map().dataset.start).toBe("");
  expect(map().dataset.end).toBe("");
});

test("dernier départ mémorisé", async () => {
  const first = render(Parcours);
  await clickMap(48.84, 2.43);
  expect(JSON.parse(localStorage.getItem("parcours.start")!)).toEqual({ lat: 48.84, lon: 2.43 });
  first.unmount();
  render(Parcours);
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.84, lon: 2.43 }));
});

test("affiche l'étape pendant le calcul puis les fiches", async () => {
  states = [running("zone"), running("graphe"), running("recherche"), done([prop("p1"), prop("p2"), prop("p3")])];
  render(Parcours);
  await generate();
  expect(screen.getByText("Téléchargement de la zone…")).toBeInTheDocument();
  noGenerate();
  await vi.advanceTimersByTimeAsync(1000);
  expect(screen.getByText("Construction du graphe…")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(1000);
  expect(screen.getByText("Recherche des parcours…")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(1000);
  expect(cards()).toHaveLength(3);
  expect(screen.queryByText("Recherche des parcours…")).toBeNull();
  const n = stateCalls();
  await vi.advanceTimersByTimeAsync(5000);
  expect(stateCalls()).toBe(n); // sondage arrêté
});

test("sondage arrêté au démontage", async () => {
  states = [running("zone")];
  const { unmount } = render(Parcours);
  await generate();
  await vi.advanceTimersByTimeAsync(2000);
  unmount();
  const n = stateCalls();
  await vi.advanceTimersByTimeAsync(5000);
  expect(stateCalls()).toBe(n);
});

test("fiche de contrôle : distance, D+, parts en pourcentage, badge conforme", async () => {
  render(Parcours);
  await generate();
  const card = within(cards()[0]);
  expect(card.getByText("12,2 km · D+ 158 m")).toBeInTheDocument();
  expect(card.getByText("Conforme")).toBeInTheDocument();
  // chaque part : libellé puis valeur, dans le même bloc
  const share = (label: string) => card.getByText(label).parentElement!;
  expect(share("Sans voiture")).toHaveTextContent(/^Sans voiture\s*92 %$/);
  expect(share("Repris")).toHaveTextContent(/^Repris\s*3 %$/);
  expect(share("Forêt")).toHaveTextContent(/^Forêt\s*40 %$/);
});

test("badge hors tolérance avec la raison", async () => {
  states = [done([prop("p1", { conforming: false, d_plus_m: 380, issues: ["D+ 380 m pour 300 m demandés (+27 %)"] })])];
  render(Parcours);
  await generate();
  const card = within(cards()[0]);
  expect(card.getByText("Hors tolérance")).toBeInTheDocument();
  expect(card.getByText("D+ 380 m pour 300 m demandés (+27 %)")).toBeInTheDocument();
});

test("sélection : la première par défaut, clic sur une autre fiche", async () => {
  states = [done([prop("p1"), prop("p2", { distance_km: 11.8 }), prop("p3")])];
  render(Parcours);
  await generate();
  expect(cards()[0]).toHaveAttribute("aria-pressed", "true");
  expect(map().dataset.selected).toBe("p1");
  expect(map().dataset.proposals).toBe("p1,p2,p3");
  await fireEvent.click(cards()[1]);
  expect(cards()[1]).toHaveAttribute("aria-pressed", "true");
  expect(cards()[0]).toHaveAttribute("aria-pressed", "false");
  expect(map().dataset.selected).toBe("p2");
  // profil d'altitude de la proposition choisie
  const chart = screen.getByRole("img", { name: /Profil/ });
  expect(JSON.parse(chart.dataset.option!).series[0].data).toEqual([[0, 50], [6, 90], [12.2, 50]]);
});

test("message quand aucune proposition", async () => {
  states = [done([], "Aucune boucle de 12 km sans voiture ici ; essaie 10 km ou décoche Sans voiture")];
  render(Parcours);
  await generate();
  expect(screen.getByText("Aucune boucle de 12 km sans voiture ici ; essaie 10 km ou décoche Sans voiture")).toBeInTheDocument();
  expect(cards()).toHaveLength(0);
  expect(screen.queryByRole("link", { name: "Télécharger le GPX" })).toBeNull();
});

test("erreur du job affichée", async () => {
  states = [{ id: "j1", status: "error", stage: null, detail: null, error: "Aucun chemin praticable près du départ", result: null }];
  render(Parcours);
  await generate();
  expect(screen.getByText("Aucun chemin praticable près du départ")).toBeInTheDocument();
  expect(generateButton()).toBeEnabled();
});

test("erreur de l'API au lancement affichée", async () => {
  startReply = () => json({ code: "invalid", detail: "Le trajet est trop long" }, 422);
  render(Parcours);
  await generate();
  expect(screen.getByText("Le trajet est trop long")).toBeInTheDocument();
});

test("lien GPX", async () => {
  states = [done([prop("p1"), prop("p2")])];
  render(Parcours);
  await generate();
  expect(screen.getByRole("link", { name: "Télécharger le GPX" })).toHaveAttribute("href", "/api/parcours/jobs/j1/proposals/p1.gpx");
  await fireEvent.click(cards()[1]);
  expect(screen.getByRole("link", { name: "Télécharger le GPX" })).toHaveAttribute("href", "/api/parcours/jobs/j1/proposals/p2.gpx");
});

const geocodeCalls = () => calls.filter((c) => c.url.startsWith("/api/parcours/geocode"));

/** Saisit `q` dans la recherche de lieu puis appuie sur Entrée. */
async function searchPlace(q: string) {
  const field = screen.getByLabelText("Rechercher un lieu");
  await fireEvent.input(field, { target: { value: q } });
  await fireEvent.keyDown(field, { key: "Enter" });
  await flush();
  return field;
}

test("recherche de lieu : rien pendant la frappe, Entrée lance la recherche, le résultat devient le départ", async () => {
  geocode = () => json([{ name: "Bois de Vincennes, Paris", lat: 48.83, lon: 2.44 }]);
  render(Parcours);
  await fireEvent.input(screen.getByLabelText("Rechercher un lieu"), { target: { value: "Vincennes" } });
  await vi.advanceTimersByTimeAsync(2000);
  expect(geocodeCalls()).toHaveLength(0); // jamais d'autocomplétion (politique Nominatim)
  await searchPlace("Vincennes");
  expect(geocodeCalls()).toHaveLength(1);
  expect(calls.some((c) => c.url === "/api/parcours/jobs")).toBe(false); // Entrée ne lance pas la génération
  await fireEvent.click(screen.getByRole("button", { name: "Bois de Vincennes, Paris" }));
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.83, lon: 2.44 }));
});

test("recherche de lieu : bouton Rechercher", async () => {
  geocode = () => json([{ name: "Barbizon", lat: 48.44, lon: 2.6 }]);
  render(Parcours);
  await fireEvent.input(screen.getByLabelText("Rechercher un lieu"), { target: { value: "Barbizon" } });
  await fireEvent.click(screen.getByRole("button", { name: "Rechercher" }));
  await flush();
  expect(geocodeCalls()).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Barbizon" })).toBeInTheDocument();
});

test("recherche de lieu indisponible : message sous le champ, formulaire utilisable", async () => {
  geocode = () => json({ code: "parcours_unavailable", detail: "Le service de recherche de lieux est indisponible" }, 503);
  render(Parcours);
  await searchPlace("Vincennes");
  expect(screen.getByText("Le service de recherche de lieux est indisponible")).toBeInTheDocument();
  await clickMap(48.84, 2.43);
  expect(generateButton()).toBeEnabled();
});

test("vider le cache des zones", async () => {
  render(Parcours);
  await fireEvent.click(screen.getByRole("button", { name: "Options" }));
  await fireEvent.click(screen.getByRole("button", { name: "Vider le cache des zones" }));
  await flush();
  expect(calls.some((c) => c.url === "/api/parcours/cache" && c.method === "DELETE")).toBe(true);
  expect(screen.getByText("Cache des zones vidé")).toBeInTheDocument();
});

test("erreur passagère pendant le sondage : nouvel essai, le suivi continue", async () => {
  states = [running("zone"), 500, running("graphe"), done([prop("p1")])];
  render(Parcours);
  await generate();
  expect(screen.getByText("Téléchargement de la zone…")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(1000); // 500 : réessayé
  expect(screen.queryByRole("alert")).toBeNull();
  noGenerate();
  await vi.advanceTimersByTimeAsync(1000);
  expect(screen.getByText("Construction du graphe…")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(1000);
  expect(cards()).toHaveLength(1);
});

test("génération introuvable (404) pendant le sondage : erreur affichée, boutons rendus", async () => {
  states = [running("zone"), 404];
  render(Parcours);
  await generate();
  await vi.advanceTimersByTimeAsync(1000);
  expect(screen.getByRole("alert")).toHaveTextContent("Génération introuvable");
  expect(screen.queryByText("Téléchargement de la zone…")).toBeNull();
  expect(generateButton()).toBeEnabled();
  await fireEvent.click(screen.getByRole("button", { name: "Options" }));
  expect(screen.getByRole("button", { name: "Vider le cache des zones" })).toBeEnabled();
  const n = stateCalls();
  await vi.advanceTimersByTimeAsync(5000);
  expect(stateCalls()).toBe(n);
});

test("panne qui dure : deux nouveaux essais puis erreur, boutons rendus", async () => {
  states = [running("zone"), 503];
  render(Parcours);
  await generate();
  await vi.advanceTimersByTimeAsync(1000);
  await vi.advanceTimersByTimeAsync(1000);
  noGenerate();
  await vi.advanceTimersByTimeAsync(1000);
  expect(stateCalls()).toBe(4); // première lecture + 1 échec + 2 nouveaux essais
  expect(screen.getByRole("alert")).toHaveTextContent("Erreur serveur");
  expect(generateButton()).toBeEnabled();
  await vi.advanceTimersByTimeAsync(5000);
  expect(stateCalls()).toBe(4);
});

test("Générer reste désactivé entre la réponse du lancement et la première lecture", async () => {
  let open!: () => void;
  stateGate = new Promise<void>((r) => (open = r));
  render(Parcours);
  await generate();
  expect(calls.some((c) => c.url === "/api/parcours/jobs/j1")).toBe(true); // lecture en attente
  noGenerate();
  open();
  await flush();
  expect(cards()).toHaveLength(3);
  await fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
  expect(generateButton()).toBeEnabled();
});

test("pas de valeur bloquée par le pas des champs numériques", async () => {
  render(Parcours);
  expect(screen.getByLabelText(/Distance/)).toHaveAttribute("step", "0.1");
  await fireEvent.click(screen.getByLabelText("Cible"));
  expect(screen.getByLabelText(/D\+ visé/)).toHaveAttribute("step", "1");
});

test("Échap ferme la liste des lieux", async () => {
  geocode = () => json([{ name: "Bois de Vincennes, Paris", lat: 48.83, lon: 2.44 }]);
  render(Parcours);
  const field = await searchPlace("Vincennes");
  expect(screen.getByRole("button", { name: "Bois de Vincennes, Paris" })).toBeInTheDocument();
  await fireEvent.keyDown(field, { key: "Escape" });
  expect(screen.queryByRole("button", { name: "Bois de Vincennes, Paris" })).toBeNull();
  expect(field).toHaveValue("Vincennes");
});

test("progression du téléchargement affichée sous l'étape", async () => {
  states = [running("zone", "Téléchargement des chemins (2/6)"), running("graphe"), done([prop("p1")])];
  render(Parcours);
  await generate();
  expect(screen.getByRole("status")).toHaveTextContent("Téléchargement de la zone…");
  expect(screen.getByText("Téléchargement des chemins (2/6)")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(1000);
  expect(screen.queryByText("Téléchargement des chemins (2/6)")).toBeNull();
});

test("aller simple : pas de D+ cible (Plat ou Max seulement)", async () => {
  render(Parcours);
  await fireEvent.click(screen.getByLabelText("Cible"));
  await fireEvent.click(screen.getByLabelText("Aller simple"));
  expect(screen.queryByLabelText("Cible")).toBeNull();
  expect(screen.queryByLabelText(/D\+ visé/)).toBeNull();
  expect(screen.getByLabelText("Plat")).toBeChecked();
  await clickMap(48.84, 2.43);
  await clickMap(48.86, 2.47);
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({ kind: "a_to_b", elevation: { mode: "flat" } });
});

test("quitter la page puis revenir reprend le suivi de la génération", async () => {
  states = [running("zone")];
  const first = render(Parcours);
  await generate();
  expect(sessionStorage.getItem("parcours.job")).toBe("j1");
  first.unmount();
  states = [running("recherche"), done([prop("p1"), prop("p2")])];
  render(Parcours);
  await flush();
  expect(screen.getByText("Recherche des parcours…")).toBeInTheDocument();
  expect(screen.getByText("Boucle de 12 km")).toBeInTheDocument(); // demande résumée au retour
  noGenerate();
  await vi.advanceTimersByTimeAsync(1000);
  expect(cards()).toHaveLength(2);
});

test("génération mémorisée inconnue du serveur (404) : oubliée sans message", async () => {
  sessionStorage.setItem("parcours.job", "j1");
  states = [404];
  render(Parcours);
  await flush();
  expect(stateCalls()).toBe(1);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(sessionStorage.getItem("parcours.job")).toBeNull();
  const n = stateCalls();
  await vi.advanceTimersByTimeAsync(5000);
  expect(stateCalls()).toBe(n);
});

test("raccourcis de distance : le choix remplit le champ et la zone explorée suit", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  const zone = map().dataset.zone;
  expect(zone).not.toBe("");
  await fireEvent.click(screen.getByRole("button", { name: "Semi" }));
  expect(screen.getByLabelText(/Distance/)).toHaveValue(21.1);
  expect(screen.getByRole("button", { name: "Semi" })).toHaveAttribute("aria-pressed", "true");
  expect(map().dataset.zone).not.toBe(zone);
  await fireEvent.click(screen.getByLabelText("Aller simple"));
  expect(map().dataset.zone).toBe("");
});

test("lieu choisi : son nom remplace les coordonnées et il est mémorisé", async () => {
  geocode = () => json([{ name: "Barbizon", lat: 48.44, lon: 2.6 }]);
  const first = render(Parcours);
  await searchPlace("Barbizon");
  await fireEvent.click(screen.getByRole("button", { name: "Barbizon" }));
  expect(screen.getByText("Barbizon")).toBeInTheDocument();
  first.unmount();
  render(Parcours);
  expect(screen.getByText("Barbizon")).toBeInTheDocument();
  await clickAndChoose(48.84, 2.43, "Partir d'ici");
  expect(screen.getByText("Point placé sur la carte")).toBeInTheDocument();
});

test("propositions : résumé de la demande, Modifier ramène au formulaire puis aux propositions", async () => {
  render(Parcours);
  await generate();
  expect(screen.getByText("Boucle de 12 km")).toBeInTheDocument();
  expect(screen.getByText("plat · sans voiture · par un point d'intérêt")).toBeInTheDocument();
  noGenerate();
  await fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
  expect(generateButton()).toBeEnabled();
  expect(screen.getByLabelText(/Distance/)).toHaveValue(12); // réglages conservés
  await fireEvent.click(screen.getByRole("button", { name: "Revenir aux 3 propositions" }));
  expect(cards()).toHaveLength(3);
});

test("précédente / suivante parcourent les propositions", async () => {
  render(Parcours);
  await generate();
  await fireEvent.click(screen.getByRole("button", { name: "Proposition suivante" }));
  expect(map().dataset.selected).toBe("p2");
  await fireEvent.click(screen.getByRole("button", { name: "Proposition précédente" }));
  await fireEvent.click(screen.getByRole("button", { name: "Proposition précédente" }));
  expect(map().dataset.selected).toBe("p3");
});

test("« Ma position » : bouton icône à côté de Rechercher, place le départ", async () => {
  vi.stubGlobal("navigator", {
    ...navigator,
    geolocation: { getCurrentPosition: (ok: PositionCallback) => ok({ coords: { latitude: 48.8, longitude: 2.3 } } as GeolocationPosition) },
  });
  render(Parcours);
  const button = screen.getByRole("button", { name: "Utiliser ma position" });
  expect(button).toHaveTextContent("");
  expect(button.previousElementSibling).toHaveTextContent("Rechercher");
  await fireEvent.click(button);
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.8, lon: 2.3 }));
});

test("menu Options : se ferme au clic ailleurs et sur Échap", async () => {
  render(Parcours);
  const toggle = screen.getByRole("button", { name: "Options" });
  expect(screen.queryByRole("button", { name: "Vider le cache des zones" })).toBeNull();
  await fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  await fireEvent.pointerDown(document.body);
  expect(screen.queryByRole("button", { name: "Vider le cache des zones" })).toBeNull();
  await fireEvent.click(toggle);
  await fireEvent.keyDown(screen.getByRole("button", { name: "Vider le cache des zones" }), { key: "Escape" });
  expect(screen.queryByRole("button", { name: "Vider le cache des zones" })).toBeNull();
  expect(toggle).toHaveFocus();
});

test("menu Options : lien vers les packs de cartes, avant « Vider le cache des zones »", async () => {
  render(Parcours);
  await fireEvent.click(screen.getByRole("button", { name: "Options" }));
  const link = screen.getByRole("link", { name: "Packs de cartes…" });
  expect(link).toHaveAttribute("href", "#/parcours/packs");
  const menu = document.getElementById("parcours-options")!;
  const items = [...menu.querySelectorAll("a, button")].map((e) => e.textContent?.trim());
  expect(items).toEqual(["Packs de cartes…", "Vider le cache des zones"]);
});

// --- envoi sur la montre ---------------------------------------------------------------

const sendCalls = () => calls.filter((c) => c.url.endsWith("/garmin"));
const SENT = "Parcours envoyé : synchronise ta montre pour le retrouver dans Navigation";

async function openSend() {
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer sur la montre" }));
  return screen.getByLabelText("Nom du parcours") as HTMLInputElement;
}
const dialog = () => screen.queryByRole("dialog", { name: "Envoyer sur la montre" });

test("envoi sur la montre avec le nom par défaut", async () => {
  render(Parcours);
  await generate();
  const field = await openSend();
  expect(field.value).toBe("Boucle 12,2 km · D+ 158 m (p1)");
  expect(field.maxLength).toBe(60);
  await fireEvent.input(field, { target: { value: "Sortie du dimanche" } });
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await flush();
  expect(sendCalls()).toEqual([
    { url: "/api/parcours/jobs/j1/proposals/p1/garmin", method: "POST", body: { name: "Sortie du dimanche" } },
  ]);
  expect(screen.getByRole("status")).toHaveTextContent(SENT);
  expect(dialog()).toBeNull();
});

test("nom vide : Envoyer désactivé", async () => {
  render(Parcours);
  await generate();
  await fireEvent.input(await openSend(), { target: { value: "   " } });
  expect(screen.getByRole("button", { name: "Envoyer" })).toBeDisabled();
});

test("double clic : une seule requête", async () => {
  let release!: () => void;
  garminGate = new Promise<void>((r) => (release = r));
  render(Parcours);
  await generate();
  await openSend();
  const send = screen.getByRole("button", { name: "Envoyer" });
  await fireEvent.click(send);
  await fireEvent.click(send);
  expect(send).toBeDisabled();
  release();
  await flush();
  expect(sendCalls()).toHaveLength(1);
});

test("erreur Garmin affichée, modale ouverte", async () => {
  garminReply = () => json({ code: "garmin_auth", detail: "Connexion Garmin requise" }, 401);
  render(Parcours);
  await generate();
  await openSend();
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await flush();
  expect(screen.getByRole("alert")).toHaveTextContent("Connexion Garmin requise");
  expect(screen.getByLabelText("Nom du parcours")).toBeInTheDocument();
  expect(dialog()).toBeInTheDocument();
});

test("job disparu : Parcours introuvable", async () => {
  garminReply = () => json({ code: "not_found", detail: "Parcours introuvable" }, 404);
  render(Parcours);
  await generate();
  await openSend();
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await flush();
  expect(screen.getByRole("alert")).toHaveTextContent("Parcours introuvable");
});

test("le formulaire s'ouvre dans une modale", async () => {
  render(Parcours);
  await generate();
  const field = await openSend();
  expect(dialog()).toContainElement(field);
  expect(field).toHaveFocus();
});

test("bandeau masqué après 6 s", async () => {
  render(Parcours);
  await generate();
  await openSend();
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await flush();
  vi.advanceTimersByTime(5999);
  await tick();
  expect(screen.getByRole("status")).toHaveTextContent(SENT);
  vi.advanceTimersByTime(1);
  await tick();
  expect(screen.queryByText(SENT)).toBeNull();
});

test("Annuler et Échap ferment sans requête", async () => {
  render(Parcours);
  await generate();
  await openSend();
  await fireEvent.click(screen.getByRole("button", { name: "Annuler" }));
  expect(dialog()).toBeNull();
  await openSend();
  await fireEvent.keyDown(dialog()!, { key: "Escape" });
  expect(dialog()).toBeNull();
  expect(sendCalls()).toHaveLength(0);
});

test("Échap pendant l'envoi : modale ouverte", async () => {
  let release!: () => void;
  garminGate = new Promise<void>((r) => (release = r));
  render(Parcours);
  await generate();
  await openSend();
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await fireEvent.keyDown(dialog()!, { key: "Escape" });
  expect(dialog()).toBeInTheDocument();
  release();
  await flush();
  expect(dialog()).toBeNull();
});

test("réouverture après envoi : modale propre", async () => {
  render(Parcours);
  await generate();
  await fireEvent.input(await openSend(), { target: { value: "Autre" } });
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await flush();
  const field = await openSend();
  expect(field.value).toBe("Boucle 12,2 km · D+ 158 m (p1)");
  expect(within(dialog()!).queryByRole("alert")).toBeNull();
});

test("erreur puis succès", async () => {
  garminReply = () => json({ code: "garmin_auth", detail: "Connexion Garmin requise" }, 401);
  render(Parcours);
  await generate();
  await openSend();
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await flush();
  garminReply = () => json({ course_id: 8000 });
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await flush();
  expect(dialog()).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent(SENT);
});

test("changer de proposition masque le bandeau", async () => {
  render(Parcours);
  await generate();
  await openSend();
  await fireEvent.click(screen.getByRole("button", { name: "Envoyer" }));
  await flush();
  await fireEvent.click(cards()[1]);
  expect(screen.queryByText(SENT)).toBeNull();
  vi.advanceTimersByTime(6000);
});

test("changer de proposition ferme la modale", async () => {
  render(Parcours);
  await generate();
  await openSend();
  await fireEvent.click(cards()[1]);
  expect(screen.queryByLabelText("Nom du parcours")).toBeNull();
  expect((await openSend()).value).toBe("Boucle 12,2 km · D+ 158 m (p2)");
});

test("Annuler ferme le panneau sans requête", async () => {
  render(Parcours);
  await generate();
  await openSend();
  await fireEvent.click(screen.getByRole("button", { name: "Annuler" }));
  expect(screen.queryByLabelText("Nom du parcours")).toBeNull();
  expect(sendCalls()).toEqual([]);
});

test("bon de commande d'une séance : distance et D+ cible préremplis, départ mémorisé gardé", async () => {
  localStorage.setItem("parcours.start", JSON.stringify({ lat: 48.84, lon: 2.43 }));
  sessionStorage.setItem("parcours.prefill", JSON.stringify({ distance_km: 12.5, d_plus_m: 150 }));
  render(Parcours);
  await flush();
  expect(screen.getByLabelText(/Distance/)).toHaveValue(12.5);
  expect(screen.getByLabelText("Cible")).toBeChecked();
  expect(screen.getByLabelText(/D\+ visé/)).toHaveValue(150);
  expect(sessionStorage.getItem("parcours.prefill")).toBeNull();
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({
    start: { lat: 48.84, lon: 2.43 }, distance_km: 12.5, elevation: { mode: "target", d_plus_m: 150 },
  });
});

test("bon de commande sans D+ : Plat", async () => {
  sessionStorage.setItem("parcours.prefill", JSON.stringify({ distance_km: 8, d_plus_m: null }));
  render(Parcours);
  await flush();
  expect(screen.getByLabelText(/Distance/)).toHaveValue(8);
  expect(screen.getByLabelText("Plat")).toBeChecked();
});

test("bon de commande avec des propositions affichées : le formulaire s'ouvre quand même", async () => {
  sessionStorage.setItem("parcours.job", "j1"); // states = done([p1,p2,p3]) par défaut
  sessionStorage.setItem("parcours.prefill", JSON.stringify({ distance_km: 10, d_plus_m: 0 }));
  render(Parcours);
  await flush();
  expect(generateButton()).toBeVisible();
  expect(screen.getByRole("button", { name: /Revenir aux 3 propositions/ })).toBeVisible();
});

// Profil de test : 12,2 km ; tracé de test : aller-retour de 2 × distanceM([48.84, 2.43], [48.85, 2.44]).
const profileChart = () => screen.getByRole("img", { name: /Profil d'altitude/ });
const halfway = () => distanceM([48.84, 2.43], [48.85, 2.44]);

test("survoler le profil place le point sur la carte, en proportion du tracé", async () => {
  render(Parcours);
  await generate();
  await fireEvent(profileChart(), new CustomEvent("echartaxis", { detail: 6.1 }));
  expect(Number(map().dataset.cursor)).toBeCloseTo(halfway(), 3);
  await fireEvent(profileChart(), new CustomEvent("echartaxis", { detail: null }));
  expect(map().dataset.cursor).toBe("");
});

test("survoler le tracé sur la carte pilote le profil", async () => {
  render(Parcours);
  await generate();
  await fireEvent(map(), new CustomEvent("maphover", { detail: halfway() }));
  // 6,1 km → point de profil le plus proche : { km: 6 }, indice 1
  expect(profileChart().dataset.pointer).toBe(JSON.stringify({ seriesIndex: 0, dataIndex: 1 }));
  await fireEvent(map(), new CustomEvent("maphover", { detail: null }));
  expect(profileChart().dataset.pointer).toBe("null");
});

test("changer de proposition efface le curseur", async () => {
  render(Parcours);
  await generate();
  await fireEvent(profileChart(), new CustomEvent("echartaxis", { detail: 6.1 }));
  await fireEvent.click(screen.getByRole("button", { name: "Proposition suivante" }));
  expect(map().dataset.cursor).toBe("");
});

test("proposition sans profil d'altitude : survoler le tracé n'affiche aucun point", async () => {
  states = [done([prop("p1", { profile: [] })])];
  render(Parcours);
  await generate();
  await fireEvent(map(), new CustomEvent("maphover", { detail: halfway() }));
  expect(map().dataset.cursor).toBe("");
});

const pathsButton = () => screen.queryByRole("button", { name: "Chemins" });
const waysCalls = () => calls.filter((c) => c.url === "/api/parcours/jobs/j1/ways").length;

test("Chemins : bouton absent sans couche, présent quand le job en a une", async () => {
  const { unmount } = render(Parcours);
  await generate();
  expect(pathsButton()).toBeNull();
  unmount();
  sessionStorage.clear(); // sinon la page reprend la génération mémorisée
  states = [withWays(done([prop("p1")]))];
  render(Parcours);
  await generate();
  expect(pathsButton()).toHaveAttribute("aria-pressed", "false");
});

test("Chemins : activer charge la couche une fois et l'envoie à la carte, avec la légende", async () => {
  states = [withWays(done([prop("p1")]))];
  render(Parcours);
  await generate();
  await fireEvent.click(pathsButton()!);
  await flush();
  expect(waysCalls()).toBe(1);
  expect(pathsButton()).toHaveAttribute("aria-pressed", "true");
  expect(map().dataset.ways).toBe("2");
  const legend = screen.getByRole("list", { name: "Légende des chemins" });
  expect(within(legend).getByText("Sans voiture")).toBeInTheDocument();
  expect(within(legend).getByText("Forêt")).toBeInTheDocument();
  expect(within(legend).getByText("Non relié au départ")).toBeInTheDocument();
  await fireEvent.click(pathsButton()!);
  expect(map().dataset.ways).toBe("");
  expect(screen.queryByRole("list", { name: "Légende des chemins" })).toBeNull();
  await fireEvent.click(pathsButton()!);
  await flush();
  expect(map().dataset.ways).toBe("2");
  expect(waysCalls()).toBe(1);
});

test("Chemins : disponible sur l'écran d'erreur", async () => {
  states = [{ id: "j1", status: "error", stage: null, detail: null, error: "Aucun chemin praticable près du départ", result: null, ways: true }];
  render(Parcours);
  await generate();
  expect(screen.getByText("Aucun chemin praticable près du départ")).toBeInTheDocument();
  await fireEvent.click(pathsButton()!);
  await flush();
  expect(map().dataset.ways).toBe("2");
});

test("Chemins : masqué pendant une nouvelle génération", async () => {
  states = [withWays(done([prop("p1")]))];
  render(Parcours);
  await generate();
  await fireEvent.click(pathsButton()!);
  await flush();
  expect(map().dataset.ways).toBe("2");
  states = [running("zone"), withWays(done([prop("p1")]))];
  await fireEvent.click(screen.getByRole("button", { name: /Modifier/ }));
  await fireEvent.click(generateButton());
  await flush();
  expect(pathsButton()).toBeNull();
  expect(map().dataset.ways).toBe("");
  await vi.advanceTimersByTimeAsync(1000);
  expect(pathsButton()).toHaveAttribute("aria-pressed", "false");
  expect(map().dataset.ways).toBe("");
});

test("Chemins : couche introuvable (404) → bouton masqué sans message", async () => {
  states = [withWays(done([prop("p1")]))];
  waysReply = () => json({ code: "not_found", detail: "Chemins introuvables" }, 404);
  render(Parcours);
  await generate();
  await fireEvent.click(pathsButton()!);
  await flush();
  expect(pathsButton()).toBeNull();
  expect(map().dataset.ways).toBe("");
  expect(screen.queryByText("Chemins introuvables")).toBeNull();
});

// --- points de passage et direction ---

/** Ajoute un point de passage par la recherche de lieu. */
async function addVia(name: string, lat: number, lon: number) {
  geocode = () => json([{ name, lat, lon }]);
  await fireEvent.click(screen.getByRole("button", { name: "Ajouter" }));
  const field = screen.getByLabelText("Rechercher un point de passage");
  await fireEvent.input(field, { target: { value: name } });
  await fireEvent.keyDown(field, { key: "Enter" });
  await flush();
  await fireEvent.click(screen.getByRole("button", { name }));
}

test("passer par : lieu cherché ajouté, numéroté, envoyé dans la demande", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  await addVia("Bord de l'étang", 48.85, 2.44);
  expect(screen.getByText("1 · Bord de l'étang")).toBeInTheDocument();
  expect(screen.queryByLabelText("Rechercher un point de passage")).toBeNull();
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.84, lon: 2.43 })); // le départ ne bouge pas
  await addVia("Moulin", 48.86, 2.45);
  expect(screen.getByText("2 · Moulin")).toBeInTheDocument();
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({ via: [{ lat: 48.85, lon: 2.44 }, { lat: 48.86, lon: 2.45 }] });
  expect(screen.getByText("plat · 2 points · sans voiture")).toBeInTheDocument();
});

test("passer par : retirer le point 1 renumérote les suivants", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  await addVia("Étang", 48.85, 2.44);
  await addVia("Moulin", 48.86, 2.45);
  await fireEvent.click(screen.getByRole("button", { name: "Retirer le point 1" }));
  expect(screen.getByText("1 · Moulin")).toBeInTheDocument();
  expect(screen.queryByText(/Étang/)).toBeNull();
  await fireEvent.click(screen.getByRole("button", { name: "Effacer les points" }));
  expect(screen.queryByText(/Moulin/)).toBeNull();
});

test("passer par : 10 points au plus", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  for (let i = 1; i <= 10; i++) await addVia(`Lieu ${i}`, 48.84 + i / 1000, 2.43);
  expect(screen.getByText("10 · Lieu 10")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Ajouter" })).toBeNull();
  expect(screen.getByText("10 points au plus")).toBeInTheDocument();
});

test("passer par : points envoyés aussi en aller simple", async () => {
  render(Parcours);
  await fireEvent.click(screen.getByLabelText("Aller simple"));
  await clickMap(48.84, 2.43);
  await clickMap(48.86, 2.47);
  await addVia("Moulin", 48.85, 2.45);
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({ kind: "a_to_b", via: [{ lat: 48.85, lon: 2.45 }], pois: false });
});

test("direction : envoyée en boucle, absente en aller simple, retrouvée au retour en boucle", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  const group = screen.getByRole("radiogroup", { name: "Direction" });
  expect(within(group).getAllByRole("radio")).toHaveLength(9);
  expect(within(group).getByLabelText("Peu importe")).toBeChecked();
  const zone = map().dataset.zone;
  await fireEvent.input(screen.getByLabelText(/Distance/), { target: { value: "20" } });
  await fireEvent.click(within(group).getByLabelText("Nord-ouest"));
  expect(map().dataset.zone).not.toBe(zone);
  await fireEvent.click(screen.getByLabelText("Aller simple"));
  expect(screen.queryByRole("radiogroup", { name: "Direction" })).toBeNull();
  await clickMap(48.86, 2.47);
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).not.toHaveProperty("direction");
  await fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
  await fireEvent.click(screen.getByLabelText("Boucle"));
  expect(screen.getByLabelText("Nord-ouest")).toBeChecked();
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({ kind: "loop", direction: "no" });
});

test("points posés : option point d'intérêt désactivée, choix mémorisé intact", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  await fireEvent.click(screen.getByLabelText("Passer par un point d'intérêt")); // décoché et mémorisé
  await addVia("Moulin", 48.85, 2.45);
  const pois = screen.getByLabelText("Passer par un point d'intérêt");
  expect(pois).toBeDisabled();
  expect(screen.getByText("Tes points de passage remplacent les points d'intérêt")).toBeInTheDocument();
  expect(localStorage.getItem("parcours.pois")).toBe("0");
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toMatchObject({ pois: true }); // indiqués sur les fiches
  await fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
  await fireEvent.click(screen.getByRole("button", { name: "Retirer le point 1" }));
  expect(screen.getByLabelText("Passer par un point d'intérêt")).toBeEnabled();
  expect(screen.getByLabelText("Passer par un point d'intérêt")).not.toBeChecked();
});

test("points posés : pas de mention « sans objectif » sur les fiches", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  await addVia("Moulin", 48.85, 2.45);
  await fireEvent.click(generateButton());
  await flush();
  expect(cards()).toHaveLength(3);
  expect(screen.queryByText("sans objectif")).toBeNull();
});

test("sans point ni direction : corps de la requête identique à aujourd'hui", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  await addVia("Moulin", 48.85, 2.45);
  await fireEvent.click(screen.getByLabelText("Est"));
  await fireEvent.click(screen.getByRole("button", { name: "Retirer le point 1" }));
  await fireEvent.click(screen.getByLabelText("Peu importe"));
  await fireEvent.click(generateButton());
  await flush();
  expect(lastBody("/api/parcours/jobs")).toEqual({
    kind: "loop", start: { lat: 48.84, lon: 2.43 }, distance_km: 10,
    elevation: { mode: "flat" }, terrain: { car_free: true, forest: false }, count: 5, pois: true,
  });
});

// --- menu au clic sur la carte ---

test("premier clic : départ posé, pas de menu", async () => {
  render(Parcours);
  expect(screen.getByText("Clique sur la carte pour placer le départ")).toBeInTheDocument();
  await clickMap(48.84, 2.43);
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.84, lon: 2.43 }));
  expect(menu()).toBeNull();
  expect(screen.getByText("Clique sur la carte : passer par là, partir de là…")).toBeInTheDocument();
});

test("clic suivant : menu, « Passer par ici » ajoute un point", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  await clickMap(48.86, 2.43);
  expect(menu()).toHaveAccessibleName("À 2,2 km du départ");
  expect(within(menu()!).getAllByRole("menuitem").map((b) => b.textContent?.trim())).toEqual([
    "Passer par ici", "Partir d'ici", "Aller de ce côté · nord", "Côtes autour d'ici",
  ]);
  await fireEvent.click(screen.getByRole("menuitem", { name: "Passer par ici" }));
  expect(menu()).toBeNull();
  expect(screen.getByText("1 · Point placé sur la carte")).toBeInTheDocument();
  expect(screen.getByText("48,86 ; 2,43")).toBeInTheDocument();
  expect(JSON.parse(map().dataset.vias!)).toEqual([{ lat: 48.86, lon: 2.43, name: null }]);
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.84, lon: 2.43 }));
});

test("menu : « Passer par ici » désactivé à 10 points", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  for (let i = 1; i <= 10; i++) await clickAndChoose(48.84 + i / 1000, 2.43, "Passer par ici");
  await clickMap(48.86, 2.43);
  expect(screen.getByRole("menuitem", { name: "Passer par ici" })).toBeDisabled();
  expect(screen.getByRole("menuitem", { name: "Partir d'ici" })).toHaveFocus();
});

test("« Partir d'ici » déplace le départ et le mémorise", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  await clickAndChoose(48.86, 2.47, "Partir d'ici");
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.86, lon: 2.47 }));
  expect(JSON.parse(localStorage.getItem("parcours.start")!)).toEqual({ lat: 48.86, lon: 2.47 });
});

test("« Aller de ce côté » choisit la direction la plus proche", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  expect(map().dataset.sector).toBe("");
  await fireEvent.input(screen.getByLabelText(/Distance/), { target: { value: "20" } });
  await clickAndChoose(48.86, 2.4, "Aller de ce côté · nord-ouest");
  expect(screen.getByLabelText("Nord-ouest")).toBeChecked();
  expect(JSON.parse(map().dataset.sector!)).toEqual({ bearing: 315, radiusKm: 8 });
  await fireEvent.click(screen.getByLabelText("Aller simple"));
  expect(map().dataset.sector).toBe("");
});

test("aller simple : « Arriver ici » déplace l'arrivée, pas de direction", async () => {
  render(Parcours);
  await fireEvent.click(screen.getByLabelText("Aller simple"));
  await clickMap(48.84, 2.43);
  await clickMap(48.86, 2.47);
  expect(menu()).toBeNull();
  await clickMap(48.87, 2.48);
  expect(within(menu()!).getAllByRole("menuitem").map((b) => b.textContent?.trim())).toEqual([
    "Passer par ici", "Partir d'ici", "Arriver ici", "Côtes autour d'ici",
  ]);
  await fireEvent.click(screen.getByRole("menuitem", { name: "Arriver ici" }));
  expect(map().dataset.end).toBe(JSON.stringify({ lat: 48.87, lon: 2.48 }));
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.84, lon: 2.43 }));
});

test("Échap, second clic, déplacement de la carte et clic ailleurs ferment le menu sans rien changer", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  const before = { ...map().dataset };
  await clickMap(48.86, 2.47);
  await fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  expect(menu()).toBeNull();
  await clickMap(48.86, 2.47);
  await clickMap(48.87, 2.48);
  expect(menu()).toBeNull();
  await clickMap(48.86, 2.47);
  await fireEvent(map(), new CustomEvent("mapmove"));
  expect(menu()).toBeNull();
  await clickMap(48.86, 2.47);
  await fireEvent.pointerDown(document.body);
  expect(menu()).toBeNull();
  // Vrai clic sur la carte : l'appui ferme le menu, le clic qui suit n'en rouvre pas un autre.
  await clickMap(48.86, 2.47);
  await fireEvent.pointerDown(map());
  await clickMap(48.87, 2.48);
  expect(menu()).toBeNull();
  await fireEvent.pointerDown(map());
  await clickMap(48.87, 2.48);
  expect(menu()).not.toBeNull();
  await clickMap(48.87, 2.48);
  expect({ ...map().dataset }).toEqual(before);
});

test("menu au clavier : flèches et Entrée", async () => {
  render(Parcours);
  await clickMap(48.84, 2.43);
  await clickMap(48.86, 2.47);
  const item = (name: string | RegExp) => screen.getByRole("menuitem", { name });
  expect(item("Passer par ici")).toHaveFocus();
  await fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
  expect(item("Partir d'ici")).toHaveFocus();
  await fireEvent.keyDown(document.activeElement!, { key: "ArrowUp" });
  await fireEvent.keyDown(document.activeElement!, { key: "ArrowUp" });
  expect(item("Côtes autour d'ici")).toHaveFocus(); // la liste tourne en rond
  await fireEvent.keyDown(document.activeElement!, { key: "Home" });
  await fireEvent.click(document.activeElement!); // Entrée sur un bouton = clic
  expect(screen.getByText("1 · Point placé sur la carte")).toBeInTheDocument();
});

test("clic pendant une génération : rien", async () => {
  states = [running("recherche")];
  render(Parcours);
  await generate();
  await clickMap(48.86, 2.47);
  expect(menu()).toBeNull();
  expect(map().dataset.start).toBe(JSON.stringify({ lat: 48.84, lon: 2.43 }));
});

test("action depuis les propositions : formulaire ouvert, propositions gardées", async () => {
  render(Parcours);
  await generate();
  await clickAndChoose(48.86, 2.47, "Passer par ici");
  expect(generateButton()).toBeEnabled();
  expect(screen.getByText("1 · Point placé sur la carte")).toBeInTheDocument();
  await fireEvent.click(screen.getByRole("button", { name: "Revenir aux 3 propositions" }));
  expect(cards()).toHaveLength(3);
  expect(map().dataset.vias).toBe(""); // ces propositions ont été demandées sans point
});

test("retour sur la page : la carte remontre les points de la demande, pas le formulaire", async () => {
  const first = render(Parcours);
  await clickMap(48.84, 2.43);
  await clickAndChoose(48.86, 2.47, "Passer par ici");
  await fireEvent.click(generateButton());
  await flush();
  first.unmount();
  render(Parcours);
  await flush();
  expect(JSON.parse(map().dataset.vias!)).toEqual([{ lat: 48.86, lon: 2.47, name: null }]);
  await fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
  expect(map().dataset.vias).toBe("");
  expect(screen.queryByText(/^1 · /)).toBeNull();
});

test.each([
  ["Passer par ici", 2],
  ["Partir d'ici", 1],
])("retour sur la page : « %s » garde les points que la carte montre", async (action, count) => {
  const first = render(Parcours);
  await clickMap(48.84, 2.43);
  await clickAndChoose(48.86, 2.47, "Passer par ici");
  await fireEvent.click(generateButton());
  await flush();
  first.unmount();
  render(Parcours);
  await flush();
  await clickAndChoose(48.87, 2.4, action);
  const shown = JSON.parse(map().dataset.vias!);
  expect(shown).toHaveLength(count);
  expect(shown[0]).toEqual({ lat: 48.86, lon: 2.47, name: null });
});

test("distance trop courte : « Passer à 14 km » relance à 14 km", async () => {
  const short = done([], "Il faut au moins 14 km pour passer par tes 2 points");
  short.result!.min_distance_km = 14;
  states = [short, done([prop("p1")])];
  render(Parcours);
  await clickMap(48.84, 2.43);
  await clickAndChoose(48.86, 2.47, "Passer par ici");
  await clickAndChoose(48.87, 2.4, "Passer par ici");
  await fireEvent.click(generateButton());
  await flush();
  expect(screen.getByText("Il faut au moins 14 km pour passer par tes 2 points")).toBeInTheDocument();
  const before = lastBody("/api/parcours/jobs") as object;
  await fireEvent.click(screen.getByRole("button", { name: "Passer à 14 km" }));
  await flush();
  expect(lastBody("/api/parcours/jobs")).toEqual({ ...before, distance_km: 14 });
  expect(cards()).toHaveLength(1);
  await fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
  expect(screen.getByLabelText(/Distance/)).toHaveValue(14);
});

test("aucune proposition sans distance minimale : pas de bouton « Passer à »", async () => {
  states = [done([], "Aucune boucle de 12 km ici ; essaie une autre distance")];
  render(Parcours);
  await generate();
  expect(screen.queryByRole("button", { name: /^Passer à/ })).toBeNull();
});
