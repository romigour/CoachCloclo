import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Climb, ClimbsResult, JobState, RouteProposal, RouteResult } from "../lib/api";
import { parseParcoursTab, type ParcoursTab } from "../lib/parcoursTabs";

vi.mock("../components/parcours/RouteMap.svelte", () => import("../test/RouteMapStub.svelte"));
vi.mock("../components/stats/EChart.svelte", () => import("../test/EChartStub.svelte"));

import Parcours from "./Parcours.svelte";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

const HOME = { lat: 48.69, lon: 6.18 };

function climb(id: string, over: Partial<Climb> = {}): Climb {
  return {
    id, name: `Rue ${id}`, length_m: 900, up_m: 110, grade: 0.07, car_free_share: 1, forest_share: 0.5, distance_km: 1.8,
    bottom: { lat: 48.7, lon: 6.1 }, top: { lat: 48.71, lon: 6.1 }, geometry: [[48.7, 6.1], [48.71, 6.1]],
    profile: [{ km: 0, ele_m: 200 }, { km: 0.9, ele_m: 310 }], ...over,
  };
}
function proposal(id: string): RouteProposal {
  return {
    id, name: id, distance_km: 12.2, d_plus_m: 158, d_minus_m: 158, car_free_share: 0.92, reused_share: 0.03, forest_share: 0.4,
    conforming: true, issues: [], objective: null, pois: [], water_share: 0, park_share: 0,
    geometry: [[48.69, 6.18], [48.7, 6.19], [48.69, 6.18]], profile: [{ km: 0, ele_m: 50 }, { km: 12.2, ele_m: 50 }],
  };
}

const GOULOT = climb("c1", { name: "Sentier du Goulot" });
const CLIMBS = [
  GOULOT,
  climb("c2", { name: "Chemin de la Vallée", distance_km: 2.5, length_m: 1600, up_m: 90, grade: 0.056 }),
  climb("c3", { name: "Grande Rue", distance_km: 3, car_free_share: 0.2, up_m: 130, grade: 0.1 }),
];

/** Tâches connues du serveur : `j1` (boucles) et `c1` (côtes), réponses successives (la dernière est répétée). */
let loops: (Partial<JobState> | number)[];
let climbs: (Partial<JobState<ClimbsResult>> | number)[];
const running = { status: "running" as const, stage: "zone" as const, result: null };
const found = (list: Climb[], message: string | null = null): Partial<JobState<ClimbsResult>> => ({ result: { climbs: list, message } });
const loopResult = (proposals: RouteProposal[], over: Partial<RouteResult> = {}): Partial<JobState> => ({
  result: { proposals, message: null, notice: null, ...over },
});
let places: { name: string; lat: number; lon: number }[];
const calls: { url: string; method: string; body: unknown }[] = [];

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
  sessionStorage.clear();
  localStorage.setItem("parcours.start", JSON.stringify(HOME));
  calls.length = 0;
  loops = [loopResult([proposal("p1"), proposal("p2")])];
  climbs = [found(CLIMBS)];
  places = [{ name: "Villers-lès-Nancy", lat: 48.67, lon: 6.15 }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url === "/api/parcours/jobs" && method === "POST") return json({ id: "j1" }, 202);
    if (url === "/api/parcours/climbs" && method === "POST") return json({ id: "c1" }, 202);
    const id = /^\/api\/parcours\/jobs\/(j1|c1)$/.exec(url)?.[1];
    if (id) {
      const list: (object | number)[] = id === "j1" ? loops : climbs;
      const next = list.length > 1 ? list.shift()! : list[0];
      if (typeof next === "number") return json({ code: "not_found", detail: "Génération introuvable" }, next);
      return json({ id, kind: id === "j1" ? "routes" : "climbs", status: "done", stage: null, detail: null, error: null, ways: false, ...next });
    }
    if (url.startsWith("/api/parcours/geocode")) return json(places);
    return json({}, 404);
  }));
});
afterEach(() => {
  location.hash = "";
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const flush = () => vi.advanceTimersByTimeAsync(0);
const second = () => vi.advanceTimersByTimeAsync(1000);

let view: ReturnType<typeof render<typeof Parcours>>;
/** La page à une adresse ; `goTo` la suit comme le fait App. */
async function open(tab: ParcoursTab = "cotes") {
  view = render(Parcours, { tab });
  await flush();
}
async function goTo(tab: ParcoursTab) {
  await view.rerender({ tab });
  await flush();
}
/** Suit l'adresse que la page vient de demander. */
const follow = () => goTo(parseParcoursTab(location.hash));

const map = () => screen.getByTestId("route-map");
const clickMap = (lat: number, lon: number) => fireEvent(map(), new CustomEvent("mapclick", { detail: { lat, lon, x: 100, y: 80 } }));
const center = () => within(screen.getByRole("group", { name: "Autour de" }));
const searchButton = () => screen.queryByRole("button", { name: "Chercher les côtes" });
async function search() {
  await fireEvent.click(searchButton()!);
  await flush();
}
const setRadius = (km: number) => fireEvent.input(screen.getByLabelText("Rayon"), { target: { value: String(km) } });
const filter = (name: string) => screen.getByRole("button", { name });
const rows = () => within(screen.getByRole("group", { name: "Côtes" })).queryAllByRole("button");
const names = () => rows().map((r) => r.querySelector("strong")?.textContent);
const row = (name: string) => rows().find((r) => r.querySelector("strong")?.textContent === name)!;
const posts = (url: string) => calls.filter((c) => c.url === url && c.method === "POST").map((c) => c.body);
const CLIMBS_URL = "/api/parcours/climbs";

test("centre : le départ par défaut ; en choisir un autre ne change pas le départ mémorisé", async () => {
  await open();
  expect(center().getByText("Ton départ")).toBeInTheDocument();
  await fireEvent.click(screen.getByRole("button", { name: "Changer le centre" }));
  await fireEvent.input(screen.getByLabelText("Rechercher un centre"), { target: { value: "Villers" } });
  await fireEvent.click(screen.getByRole("button", { name: "Rechercher" }));
  await flush();
  await fireEvent.click(screen.getByRole("button", { name: "Villers-lès-Nancy" }));
  expect(center().getByText("Villers-lès-Nancy")).toBeInTheDocument();
  expect(screen.queryByLabelText("Rechercher un centre")).toBeNull();
  expect(JSON.parse(localStorage.getItem("parcours.start")!)).toEqual(HOME);
  await search();
  expect(posts(CLIMBS_URL)).toEqual([{ center: { lat: 48.67, lon: 6.15 }, radius_km: 5 }]);
  await fireEvent.click(screen.getByRole("button", { name: "Revenir au départ" }));
  expect(center().getByText("Ton départ")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Revenir au départ" })).toBeNull();
});

test("sans départ : premier clic sur la carte, centre placé, départ toujours vide", async () => {
  localStorage.clear();
  await open();
  expect(searchButton()).toBeDisabled();
  expect(screen.getByLabelText("Rechercher un centre")).toBeInTheDocument();
  await clickMap(48.7, 6.2);
  expect(center().getByText("Point placé sur la carte")).toBeInTheDocument();
  expect(localStorage.getItem("parcours.start")).toBeNull();
  expect(map().dataset.start).toBe("");
  await search();
  expect(posts(CLIMBS_URL)).toEqual([{ center: { lat: 48.7, lon: 6.2 }, radius_km: 5 }]);
});

test("chercher envoie centre et rayon ; le bouton disparaît, puis revient si le rayon change", async () => {
  climbs = [running, { ...running, stage: "cotes" }, found(CLIMBS)];
  await open();
  await setRadius(8);
  expect(screen.getByText("8 km")).toBeInTheDocument();
  await search();
  expect(posts(CLIMBS_URL)).toEqual([{ center: HOME, radius_km: 8 }]);
  expect(searchButton()).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent("Relevé des côtes");
  expect(screen.getByLabelText("Rayon")).toBeDisabled();
  await second();
  expect(screen.getByRole("status")).toHaveTextContent("Relevé des côtes…");
  await second();
  expect(screen.queryByRole("status")).toBeNull();
  expect(names()).toEqual(["Sentier du Goulot"]);
  expect(searchButton()).toBeNull();
  await setRadius(5);
  expect(searchButton()).toBeEnabled();
  await setRadius(8);
  expect(searchButton()).toBeNull();
});

test("rayon changé sans relancer : liste et textes de la dernière recherche", async () => {
  climbs = [found([climb("c9", { up_m: 40 })])];
  await open();
  await search();
  await setRadius(9);
  expect(screen.getByText("Aucune côte de ce type à 5 km ; voici les plus hautes")).toBeInTheDocument();
  expect(names()).toEqual(["Rue c9"]);
  expect(posts(CLIMBS_URL)).toHaveLength(1);
});

test("filtres par défaut, ajout de « Longues », retrait de « Sans voiture », sans nouvelle requête", async () => {
  await open();
  await search();
  const pressed = () => ["Courtes et raides", "Longues", "Gros D+", "Sans voiture"].filter((n) => filter(n).getAttribute("aria-pressed") === "true");
  expect(pressed()).toEqual(["Gros D+", "Sans voiture"]);
  expect(names()).toEqual(["Sentier du Goulot"]);
  expect(screen.getByRole("heading", { name: "1 côte" })).toBeInTheDocument();
  await fireEvent.click(filter("Longues"));
  expect(names()).toEqual(["Sentier du Goulot", "Chemin de la Vallée"]);
  await fireEvent.click(filter("Sans voiture"));
  expect(names()).toEqual(["Sentier du Goulot", "Chemin de la Vallée", "Grande Rue"]);
  expect(screen.getByRole("heading", { name: "3 côtes" })).toBeInTheDocument();
  await fireEvent.change(screen.getByLabelText("Trier"), { target: { value: "steep" } });
  expect(names()).toEqual(["Grande Rue", "Sentier du Goulot", "Chemin de la Vallée"]);
  expect(posts(CLIMBS_URL)).toHaveLength(1);
});

test("une ligne : nom, longueur, D+, distance et pente", async () => {
  await open();
  await search();
  expect(row("Sentier du Goulot")).toHaveTextContent("900 m · +110 m · à 1,8 km");
  expect(row("Sentier du Goulot")).toHaveTextContent("7,0 %");
});

test("aucune côte de ce type : message et 10 plus hautes, sans tri", async () => {
  climbs = [found(Array.from({ length: 12 }, (_, i) => climb(`c${i}`, { up_m: 30 + i })))];
  await open();
  await search();
  expect(screen.getByText("Aucune côte de ce type à 5 km ; voici les plus hautes")).toBeInTheDocument();
  expect(names()).toHaveLength(10);
  expect(names()[0]).toBe("Rue c11");
  expect(screen.queryByLabelText("Trier")).toBeNull();
});

test("aucune côte du tout : message du serveur", async () => {
  climbs = [found([], "Aucune côte à 5 km")];
  await open();
  await search();
  expect(screen.getByText("Aucune côte à 5 km")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Longues" })).toBeNull();
});

test("plus de 50 côtes : « Afficher plus », puis retour à 50 quand les filtres changent", async () => {
  climbs = [found(Array.from({ length: 120 }, (_, i) => climb(`c${i}`, { distance_km: i / 30 })))];
  await open();
  await search();
  expect(screen.getByRole("heading", { name: "120 côtes" })).toBeInTheDocument();
  expect(rows()).toHaveLength(50);
  await fireEvent.click(screen.getByRole("button", { name: "Afficher plus" }));
  expect(rows()).toHaveLength(100);
  await fireEvent.click(screen.getByRole("button", { name: "Afficher plus" }));
  expect(rows()).toHaveLength(120);
  expect(screen.queryByRole("button", { name: "Afficher plus" })).toBeNull();
  await fireEvent.click(filter("Longues"));
  expect(rows()).toHaveLength(50);
});

test("côtes de même nom numérotées", async () => {
  climbs = [found([climb("c1", { name: "Rue des Prés", distance_km: 1 }), climb("c2", { name: "Rue des Prés", distance_km: 2 })])];
  await open();
  await search();
  expect(names()).toEqual(["Rue des Prés (1)", "Rue des Prés (2)"]);
});

test("choisir une côte puis la masquer par un filtre : plus de côte choisie", async () => {
  await open();
  await search();
  await fireEvent.click(filter("Sans voiture"));
  await fireEvent.click(row("Grande Rue"));
  expect(row("Grande Rue")).toHaveAttribute("aria-pressed", "true");
  await fireEvent.click(filter("Sans voiture"));
  expect(rows().filter((r) => r.getAttribute("aria-pressed") === "true")).toEqual([]);
});

test("nouvelle recherche : la côte choisie est oubliée, même si un numéro revient", async () => {
  await open();
  await search();
  await fireEvent.click(row("Sentier du Goulot"));
  climbs = [found([climb("c1", { name: "Autre côte" })])];
  await setRadius(6);
  await search();
  expect(row("Autre côte")).toHaveAttribute("aria-pressed", "false");
});

test("changer d'onglet garde la saisie, les boucles et les côtes", async () => {
  await open("creer");
  await fireEvent.input(screen.getByLabelText(/Distance/), { target: { value: "12" } });
  await fireEvent.click(screen.getByRole("button", { name: /^Générer/ }));
  await flush();
  expect(screen.getAllByRole("button", { name: /Proposition \d/ })).toHaveLength(2);
  expect(map().dataset.proposals).toBe("p1,p2");
  await goTo("cotes");
  // Les boucles ne se mélangent pas aux côtes.
  expect(map().dataset.proposals).toBe("");
  expect(screen.queryByRole("link", { name: "Télécharger le GPX" })).toBeNull();
  await search();
  await fireEvent.click(filter("Longues"));
  await fireEvent.click(row("Chemin de la Vallée"));
  await goTo("creer");
  expect(screen.getAllByRole("button", { name: /Proposition \d/ })).toHaveLength(2);
  expect(screen.getByRole("link", { name: "Télécharger le GPX" })).toHaveAttribute("href", "/api/parcours/jobs/j1/proposals/p1.gpx");
  await fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
  expect(screen.getByLabelText(/Distance/)).toHaveValue(12);
  await goTo("cotes");
  expect(filter("Longues")).toHaveAttribute("aria-pressed", "true");
  expect(row("Chemin de la Vallée")).toHaveAttribute("aria-pressed", "true");
});

test("les onglets sont des liens, l'onglet ouvert est annoncé", async () => {
  await open();
  const tabs = within(screen.getByRole("navigation", { name: "Parcours" })).getAllByRole("link");
  expect(tabs.map((a) => [a.textContent, a.getAttribute("href"), a.getAttribute("aria-current")])).toEqual([
    ["Créer un parcours", "#/parcours", null],
    ["Découvrir les côtes", "#/parcours/cotes", "page"],
  ]);
});

test("recherche de côtes pendant une génération : « Génération annulée » dans Créer", async () => {
  loops = [running, { ...running, status: "cancelled", stage: null }];
  await open("creer");
  await fireEvent.click(screen.getByRole("button", { name: /^Générer/ }));
  await flush();
  expect(screen.getByRole("status")).toHaveTextContent("Génération en cours");
  await goTo("cotes");
  expect(screen.queryByRole("status")).toBeNull();
  await search();
  await second();
  expect(names()).toEqual(["Sentier du Goulot"]);
  expect(screen.queryByRole("alert")).toBeNull();
  await goTo("creer");
  expect(screen.getByRole("alert")).toHaveTextContent("Génération annulée");
  expect(screen.getByRole("button", { name: /^Générer/ })).toBeEnabled();
});

test("génération lancée pendant une recherche de côtes : « Recherche annulée », le bouton revient", async () => {
  climbs = [running, { ...running, status: "cancelled", stage: null }];
  await open();
  await search();
  await second();
  expect(screen.getByRole("alert")).toHaveTextContent("Recherche annulée");
  expect(searchButton()).toBeEnabled();
});

test("recherche en échec : message du serveur dans Découvrir seulement", async () => {
  climbs = [{ status: "error", error: "Serveur de cartes saturé" }];
  await open();
  await search();
  expect(screen.getByRole("alert")).toHaveTextContent("Serveur de cartes saturé");
  expect(searchButton()).toBeEnabled();
  await goTo("creer");
  expect(screen.queryByRole("alert")).toBeNull();
});

test("« Côtes autour d'ici » ouvre Découvrir centré, sans lancer", async () => {
  await open("creer");
  await clickMap(48.71, 6.21);
  expect(screen.getAllByRole("menuitem").at(-1)).toHaveTextContent("Côtes autour d'ici");
  await fireEvent.click(screen.getByRole("menuitem", { name: "Côtes autour d'ici" }));
  expect(location.hash).toBe("#/parcours/cotes");
  await follow();
  expect(center().getByText("Point placé sur la carte")).toBeInTheDocument();
  expect(posts(CLIMBS_URL)).toEqual([]);
  expect(JSON.parse(localStorage.getItem("parcours.start")!)).toEqual(HOME);
  await search();
  expect(posts(CLIMBS_URL)).toEqual([{ center: { lat: 48.71, lon: 6.21 }, radius_km: 5 }]);
});

test("changer d'onglet ferme le menu de la carte", async () => {
  await open("creer");
  await clickMap(48.71, 6.21);
  expect(screen.getByRole("menu")).toBeInTheDocument();
  await goTo("cotes");
  expect(screen.queryByRole("menu")).toBeNull();
});

test("menu de Découvrir : « Centrer ici » et « Partir d'ici »", async () => {
  await open();
  await clickMap(48.7, 6.2);
  expect(screen.getAllByRole("menuitem").map((b) => b.textContent?.trim())).toEqual(["Centrer ici", "Partir d'ici"]);
  expect(screen.getByRole("menu")).toHaveAccessibleName("À 1,8 km du centre");
  await fireEvent.click(screen.getByRole("menuitem", { name: "Centrer ici" }));
  expect(center().getByText("Point placé sur la carte")).toBeInTheDocument();
  expect(JSON.parse(localStorage.getItem("parcours.start")!)).toEqual(HOME);
  await clickMap(48.72, 6.22);
  await fireEvent.click(screen.getByRole("menuitem", { name: "Partir d'ici" }));
  expect(JSON.parse(localStorage.getItem("parcours.start")!)).toEqual({ lat: 48.72, lon: 6.22 });
  expect(center().getByText("Point placé sur la carte")).toBeInTheDocument(); // le centre choisi ne suit pas
  expect(posts(CLIMBS_URL)).toEqual([]);
});

test("retour sur la page : dernières côtes reprises, avec leur centre et leur rayon", async () => {
  await open();
  await clickMap(48.7, 6.2);
  await fireEvent.click(screen.getByRole("menuitem", { name: "Centrer ici" }));
  await setRadius(8);
  await search();
  view.unmount();
  await open();
  expect(names()).toEqual(["Sentier du Goulot"]);
  expect(screen.getByLabelText("Rayon")).toHaveValue("8");
  expect(searchButton()).toBeNull();
  expect(posts(CLIMBS_URL)).toHaveLength(1);
});

test("« Chemins » n'est plus proposé après une recherche de côtes", async () => {
  loops = [{ ...loopResult([proposal("p1")]), ways: true }];
  await open("creer");
  await fireEvent.click(screen.getByRole("button", { name: /^Générer/ }));
  await flush();
  expect(screen.getByRole("button", { name: "Chemins" })).toBeInTheDocument();
  await goTo("cotes");
  expect(screen.queryByRole("button", { name: "Chemins" })).toBeNull();
  await search();
  await goTo("creer");
  expect(screen.queryByRole("button", { name: "Chemins" })).toBeNull();
});

// --- carte et fiche ---
const clickClimb = (id: string) => fireEvent(map(), new CustomEvent("climbclick", { detail: id }));
const dragCenter = (lat: number, lon: number) => fireEvent(map(), new CustomEvent("circlemove", { detail: { lat, lon } }));
const circle = () => JSON.parse(map().dataset.circle || "null");
const card = () => within(screen.getByRole("region", { name: "Côte choisie" }));

test("la carte montre les côtes filtrées, et seulement dans Découvrir", async () => {
  await open();
  expect(map().dataset.climbs).toBe("");
  expect(screen.queryByText("Pente moyenne")).toBeNull();
  await search();
  expect(map().dataset.climbs).toBe("Sentier du Goulot");
  expect(screen.getByText("Pente moyenne")).toBeInTheDocument();
  await fireEvent.click(filter("Sans voiture"));
  expect(map().dataset.climbs).toBe("Sentier du Goulot,Grande Rue");
  await goTo("creer");
  expect(map().dataset.climbs).toBe("");
  expect(map().dataset.circle).toBe("");
  expect(screen.queryByText("Pente moyenne")).toBeNull();
});

test("la carte montre toutes les côtes filtrées, sous leur nom numéroté, au-delà des 50 de la liste", async () => {
  climbs = [found(Array.from({ length: 60 }, (_, i) => climb(`c${i}`, { name: "Rue des Prés", distance_km: i / 30 })))];
  await open();
  await search();
  expect(rows()).toHaveLength(50);
  expect(map().dataset.climbs!.split(",")).toHaveLength(60);
  expect(map().dataset.climbs).toContain("Rue des Prés (60)");
  await clickClimb("c59");
  expect(rows()).toHaveLength(60); // la côte choisie sur la carte est dans la liste
  expect(row("Rue des Prés (60)")).toHaveAttribute("aria-pressed", "true");
});

test("cliquer une côte sur la carte la choisit dans la liste et ouvre sa fiche", async () => {
  await open();
  await search();
  expect(screen.queryByRole("region", { name: "Côte choisie" })).toBeNull();
  await clickClimb("c1");
  expect(row("Sentier du Goulot")).toHaveAttribute("aria-pressed", "true");
  expect(map().dataset.climb).toBe("c1");
  expect(card().getByText("Sentier du Goulot")).toBeInTheDocument();
  expect(screen.queryByRole("menu")).toBeNull();
  await fireEvent.click(filter("Gros D+"));
  await fireEvent.click(filter("Courtes et raides"));
  await fireEvent.click(filter("Longues"));
  expect(map().dataset.climb).toBe("");
  expect(screen.queryByRole("region", { name: "Côte choisie" })).toBeNull();
});

test("fiche : longueur, D+, pente, part sans voiture et profil", async () => {
  climbs = [found([climb("c1", { name: "Sentier du Goulot", length_m: 1240, up_m: 123, grade: 0.099, car_free_share: 0.96 })])];
  await open();
  await search();
  await fireEvent.click(row("Sentier du Goulot"));
  for (const text of ["1,2 km", "123 m", "9,9 %", "96 %"]) expect(card().getByText(text)).toBeInTheDocument();
  expect(card().getByRole("img", { name: /Profil/ })).toBeInTheDocument();
  await goTo("creer");
  expect(screen.queryByRole("region", { name: "Côte choisie" })).toBeNull();
});

test("le cercle suit le centre et le rayon", async () => {
  await open();
  expect(circle()).toMatchObject({ center: HOME, radiusKm: 5 });
  await setRadius(7);
  expect(circle()).toMatchObject({ center: HOME, radiusKm: 7 });
});

test("déplacer le cercle change le centre, pas le départ, sans lancer", async () => {
  await open();
  await search();
  await dragCenter(48.72, 6.15);
  expect(circle().center).toEqual({ lat: 48.72, lon: 6.15 });
  expect(center().getByText("Point placé sur la carte")).toBeInTheDocument();
  expect(JSON.parse(localStorage.getItem("parcours.start")!)).toEqual(HOME);
  expect(map().dataset.start).toBe(JSON.stringify(HOME));
  expect(posts(CLIMBS_URL)).toHaveLength(1);
  expect(names()).toEqual(["Sentier du Goulot"]);
  expect(searchButton()).toBeEnabled();
});

test("pendant la recherche, le centre ne bouge pas", async () => {
  climbs = [running];
  await open();
  await search();
  await dragCenter(48.72, 6.15);
  await clickMap(48.72, 6.15);
  expect(circle().center).toEqual(HOME);
  expect(screen.queryByRole("menu")).toBeNull();
});

test("survol du profil d'une côte : point sur la carte, et l'inverse", async () => {
  await open();
  await search();
  await fireEvent.click(row("Sentier du Goulot"));
  const chart = () => card().getByRole("img", { name: /Profil/ });
  await fireEvent(chart(), new CustomEvent("echartaxis", { detail: 0.45 }));
  // à mi-profil : la moitié du tracé (1 112 m)
  expect(Number(map().dataset.cursor)).toBeCloseTo(556, 0);
  await fireEvent(chart(), new CustomEvent("echartaxis", { detail: null }));
  expect(map().dataset.cursor).toBe("");
  await fireEvent(map(), new CustomEvent("maphover", { detail: 1112 }));
  expect(chart().dataset.pointer).toContain('"dataIndex":1');
});

// --- « Boucle qui y passe » ---
const GENERATE = /^Générer/;
const JOBS_URL = "/api/parcours/jobs";
const REF = { bottom: GOULOT.bottom, top: GOULOT.top, length_m: 900 };
const imposeButton = () => screen.getByRole("button", { name: "Boucle qui y passe" });
/** Choisit une côte dans Découvrir (déjà ouvert) et l'impose ; la page passe à Créer. */
async function impose(name = "Sentier du Goulot") {
  await fireEvent.click(row(name));
  await fireEvent.click(imposeButton());
  await follow();
}
async function generate() {
  await fireEvent.click(screen.getByRole("button", { name: GENERATE }));
  await flush();
}
const viaRows = () => within(screen.getByRole("list", { name: "Passer par" })).getAllByRole("listitem").map((li) => li.querySelector("strong")!.textContent);
const tooFar = (over: Partial<RouteResult> = {}) => loopResult([], { message: "Cette côte est trop loin", too_far: true, ...over });

test("« Boucle qui y passe » : onglet Créer, côte dans « Passer par », rien de lancé", async () => {
  await open("creer");
  await fireEvent.click(screen.getByRole("radio", { name: "Aller simple" }));
  await goTo("cotes");
  await search();
  await impose();
  expect(location.hash).toBe("#/parcours");
  expect(screen.getByRole("radio", { name: "Boucle" })).toBeChecked();
  expect(viaRows()).toEqual(["Côte : Sentier du Goulot"]);
  expect(screen.getByText("900 m · 7,0 %")).toBeInTheDocument();
  expect(JSON.parse(map().dataset.imposed!)).toMatchObject({ name: "Sentier du Goulot", grade: 0.07, geometry: GOULOT.geometry });
  expect(posts(JOBS_URL)).toEqual([]);
  await goTo("cotes");
  expect(map().dataset.imposed).toBe(""); // Découvrir montre les côtes trouvées
});

test("la demande envoie climb {bottom, top, length_m}, sans id ni nom", async () => {
  await open();
  await search();
  await impose();
  await generate();
  expect(posts(JOBS_URL)).toEqual([{
    kind: "loop", start: HOME, distance_km: 10, elevation: { mode: "flat" }, terrain: { car_free: true, forest: false },
    count: 5, pois: true, climb: REF,
  }]);
});

test("résumé : « 1 côte · 2 points » ; la côte passe avant les points", async () => {
  await open();
  await search();
  await impose();
  for (const [lat, lon] of [[48.71, 6.19], [48.72, 6.2]]) {
    await clickMap(lat, lon);
    await fireEvent.click(screen.getByRole("menuitem", { name: "Passer par ici" }));
  }
  expect(viaRows()).toEqual(["Côte : Sentier du Goulot", "1 · Point placé sur la carte", "2 · Point placé sur la carte"]);
  expect(screen.getByText("Boucle de 10 km · plat · 1 côte · 2 points · sans voiture")).toBeInTheDocument();
  await generate();
  expect(posts(JOBS_URL)[0]).toMatchObject({ climb: REF, via: [{ lat: 48.71, lon: 6.19 }, { lat: 48.72, lon: 6.2 }] });
  expect(screen.getByText("plat · 1 côte · 2 points · sans voiture")).toBeInTheDocument();
});

test("une seule côte : la seconde remplace la première", async () => {
  await open();
  await search();
  await fireEvent.click(filter("Longues"));
  await impose();
  await goTo("cotes");
  await impose("Chemin de la Vallée");
  expect(viaRows()).toEqual(["Côte : Chemin de la Vallée"]);
});

test("retirer la côte : demande identique à aujourd'hui", async () => {
  await open();
  await search();
  await impose();
  expect(screen.getByLabelText("Passer par un point d'intérêt")).toBeDisabled();
  expect(screen.getByText("Ta côte remplace les points d'intérêt")).toBeInTheDocument();
  await fireEvent.click(screen.getByRole("button", { name: "Retirer la côte" }));
  expect(screen.queryByRole("list", { name: "Passer par" })).toBeNull();
  expect(screen.getByLabelText("Passer par un point d'intérêt")).toBeChecked();
  expect(map().dataset.imposed).toBe("");
  await generate();
  expect(posts(JOBS_URL)).toEqual([{
    kind: "loop", start: HOME, distance_km: 10, elevation: { mode: "flat" }, terrain: { car_free: true, forest: false },
    count: 5, pois: true,
  }]);
});

test("« Effacer les points » retire aussi la côte ; un aller simple l'envoie", async () => {
  await open();
  await search();
  await impose();
  await fireEvent.click(screen.getByRole("radio", { name: "Aller simple" }));
  await clickMap(48.75, 6.25); // l'arrivée
  await generate();
  expect(posts(JOBS_URL)[0]).toMatchObject({ kind: "a_to_b", climb: REF });
  await fireEvent.click(screen.getByRole("button", { name: "Modifier" }));
  await fireEvent.click(screen.getByRole("button", { name: "Effacer les points" }));
  expect(screen.queryByText("Côte : Sentier du Goulot")).toBeNull();
});

test("10 points posés : bouton désactivé et expliqué ; avec une côte, 9 points au plus", async () => {
  await open("creer");
  const add = async () => {
    await clickMap(48.71, 6.19);
    await fireEvent.click(screen.getByRole("menuitem", { name: "Passer par ici" }));
  };
  for (let i = 0; i < 10; i++) await add();
  await goTo("cotes");
  await search();
  await fireEvent.click(row("Sentier du Goulot"));
  expect(imposeButton()).toBeDisabled();
  expect(screen.getByText("10 points de passage au plus : retires-en un")).toBeInTheDocument();
  await goTo("creer");
  await fireEvent.click(screen.getByRole("button", { name: "Retirer le point 10" }));
  expect(screen.getByRole("button", { name: "Ajouter" })).toBeInTheDocument();
  await goTo("cotes");
  expect(screen.queryByText("10 points de passage au plus : retires-en un")).toBeNull();
  await fireEvent.click(imposeButton());
  await follow();
  expect(viaRows()).toHaveLength(10);
  expect(screen.queryByRole("button", { name: "Ajouter" })).toBeNull();
  await clickMap(48.71, 6.19);
  expect(screen.getByRole("menuitem", { name: "Passer par ici" })).toBeDisabled();
  await goTo("cotes");
  expect(imposeButton()).toBeEnabled(); // remplacer la côte reste possible
});

test("imposer une côte laisse les propositions accessibles", async () => {
  await open("creer");
  await generate();
  await goTo("cotes");
  await search();
  await impose();
  expect(screen.getByRole("button", { name: GENERATE })).toBeVisible();
  await fireEvent.click(screen.getByRole("button", { name: "Revenir aux 2 propositions" }));
  expect(screen.getAllByRole("button", { name: /Proposition \d/ })).toHaveLength(2);
  expect(map().dataset.imposed).toBe(""); // ces boucles ne l'avaient pas
});

test("côte trop loin : « Partir du bas de la côte » déplace le départ et relance", async () => {
  loops = [tooFar({ message: "Il faut au moins 14 km pour passer par cette côte", min_distance_km: 14 })];
  await open();
  await search();
  await impose();
  await generate();
  expect(screen.getByRole("button", { name: "Passer à 14 km" })).toBeInTheDocument();
  loops = [loopResult([proposal("p1")])];
  await fireEvent.click(screen.getByRole("button", { name: "Partir du bas de la côte" }));
  await flush();
  const [first, second] = posts(JOBS_URL) as Record<string, unknown>[];
  expect(second).toEqual({ ...first, start: GOULOT.bottom });
  expect(JSON.parse(localStorage.getItem("parcours.start")!)).toEqual(GOULOT.bottom);
  expect(localStorage.getItem("parcours.startName")).toBe("Bas de la côte (Sentier du Goulot)");
  expect(screen.getAllByRole("button", { name: /Proposition \d/ })).toHaveLength(1);
});

test("côte trop loin, départ déjà au bas (50 m) : pas de bouton", async () => {
  localStorage.setItem("parcours.start", JSON.stringify({ lat: GOULOT.bottom.lat + 0.0004, lon: GOULOT.bottom.lon }));
  loops = [tooFar()];
  await open();
  await search();
  await impose();
  await generate();
  expect(screen.getByText("Cette côte est trop loin")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Partir du bas de la côte" })).toBeNull();
});

test("points trop loin sans côte : pas de bouton", async () => {
  loops = [tooFar({ message: "Il faut au moins 14 km", min_distance_km: 14 })];
  await open("creer");
  await generate();
  expect(screen.getByRole("button", { name: "Passer à 14 km" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Partir du bas de la côte" })).toBeNull();
});

test("retour sur la page : nom et tracé de la côte gardés", async () => {
  await open();
  await search();
  await impose();
  await generate();
  view.unmount();
  await open("creer");
  expect(JSON.parse(map().dataset.imposed!)).toMatchObject({ name: "Sentier du Goulot", ref: REF });
  // une action sur la carte repart de la demande montrée
  await clickMap(48.71, 6.19);
  await fireEvent.click(screen.getByRole("menuitem", { name: "Passer par ici" }));
  expect(viaRows()).toEqual(["Côte : Sentier du Goulot", "1 · Point placé sur la carte"]);
  await fireEvent.click(screen.getByRole("button", { name: "Retirer la côte" }));
  await generate();
  expect(sessionStorage.getItem("parcours.climb")).toBeNull();
});

test("aucun bouton ni lien « Séance de côtes »", async () => {
  await open();
  await search();
  await fireEvent.click(row("Sentier du Goulot"));
  await tick();
  expect(screen.queryByText(/Séance de côtes/)).toBeNull();
});
