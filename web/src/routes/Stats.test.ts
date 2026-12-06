import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { PersonalRecord, RaceInfo, Shoe, StatActivity, Zones } from "../lib/api";

vi.mock("../components/stats/EChart.svelte", () => import("../test/EChartStub.svelte"));

const zones = vi.hoisted(() => ({ value: null as Zones | null }));
vi.mock("../lib/zones.svelte", () => ({ currentZones: () => zones.value }));

import Stats from "./Stats.svelte";

function act(id: number, date: string, family: StatActivity["family"], duration_s: number, distance_m: number): StatActivity {
  return {
    id, garmin_id: 1000 + id, date, start: `${date}T08:00:00`, name: `Séance ${id}`, family,
    type_key: family === "bike" ? "cycling" : "running",
    duration_s, distance_m, d_plus_m: 50, avg_hr: 140, max_hr: 170, vo2max: null, hr_zones_s: null, race: null,
    calories: null, active_calories: null,
  };
}

const ACTS = [
  act(1, "2024-05-01", "run", 3600, 10000), // hors des 12 derniers mois
  act(2, "2026-06-15", "bike", 5400, 40000),
  act(3, "2026-10-01", "run", 3000, 9000),
];

let activities: StatActivity[] = ACTS;
let records: PersonalRecord[] = [];
let shoes: Shoe[] = [];
/** Réponse des appels d'écriture (PUT / DELETE /api/races/…) ; par défaut 200 {}. */
let write: (method: string, url: string, body: unknown) => Response = () => new Response("{}", { status: 200 });

beforeEach(() => {
  vi.setSystemTime(new Date(2026, 9, 30));
  activities = ACTS;
  records = [];
  shoes = [];
  zones.value = null;
  write = () => new Response("{}", { status: 200 });
  localStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method !== "GET") return write(method, url, init?.body ? JSON.parse(String(init.body)) : null);
    let body: unknown = {};
    if (url === "/api/stats/activities") body = { activities };
    else if (url === "/api/stats/records") body = { records };
    else if (url === "/api/stats/shoes") body = { shoes };
    return new Response(JSON.stringify(body), { status: 200 });
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const kpi = async (label: string) => within(await screen.findByRole("group", { name: label }));

test("shows KPIs for the default 12-month period", async () => {
  render(Stats, { history: null, onimport: () => {} });
  expect((await kpi("Séances")).getByText("2")).toBeInTheDocument();
});

test("changing sport filter recomputes", async () => {
  render(Stats, { history: null, onimport: () => {} });
  expect((await kpi("Km de course")).getByText("9")).toBeInTheDocument();
  await fireEvent.change(screen.getByLabelText("Sport"), { target: { value: "bike" } });
  expect((await kpi("Km de course")).getByText("0")).toBeInTheDocument();
  expect((await kpi("Séances")).getByText("1")).toBeInTheDocument();
});

test("empty period shows explicit empty state", async () => {
  activities = [];
  render(Stats, { history: null, onimport: () => {} });
  expect((await screen.findAllByText("Pas assez de données sur cette période")).length).toBeGreaterThan(0);
  expect(screen.queryAllByRole("img")).toHaveLength(0);
});

test("no activity and no import yet: call to action imports the history", async () => {
  activities = [];
  const onimport = vi.fn();
  render(Stats, { history: { status: "idle", imported: 0, error: null, total: 0, finished_at: null }, onimport });
  await fireEvent.click(await screen.findByRole("button", { name: "Importer mon historique Garmin" }));
  expect(onimport).toHaveBeenCalledOnce();
  expect(screen.queryByRole("group", { name: "Séances" })).toBeNull();
});

test("no call to action once activities exist", async () => {
  render(Stats, { history: { status: "idle", imported: 0, error: null, total: 0, finished_at: null }, onimport: () => {} });
  await kpi("Séances");
  expect(screen.queryByRole("button", { name: "Importer mon historique Garmin" })).toBeNull();
});

test("history running banner", async () => {
  render(Stats, { history: { status: "running", imported: 42, error: null, total: 0, finished_at: null }, onimport: () => {} });
  expect(await screen.findByText("Import de l'historique en cours… (42 nouvelles)")).toBeInTheDocument();
});

test("history error banner calls onimport", async () => {
  const onimport = vi.fn();
  render(Stats, { history: { status: "error", imported: 3, error: "Import interrompu", total: 0, finished_at: null }, onimport });
  expect(await screen.findByText(/Import interrompu/)).toBeInTheDocument();
  await fireEvent.click(screen.getByRole("button", { name: "Reprendre" }));
  expect(onimport).toHaveBeenCalledTimes(1);
});

test("filters survive a throwing localStorage", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("denied");
  });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("denied");
  });
  render(Stats, { history: null, onimport: () => {} });
  expect((await kpi("Séances")).getByText("2")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "12 derniers mois" })).toHaveAttribute("aria-pressed", "true");
});

test("filters are remembered in localStorage", async () => {
  localStorage.setItem("coach.stats.filters", JSON.stringify({ choice: { kind: "all" }, sport: "running", metric: "km" }));
  render(Stats, { history: null, onimport: () => {} });
  // Tout l'historique, course seule : 2 séances (2024 et 2026), pas de variation
  const seances = await kpi("Séances");
  expect(seances.getByText("2")).toBeInTheDocument();
  expect(seances.getByText("—")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Tout" })).toHaveAttribute("aria-pressed", "true");
  await fireEvent.click(screen.getByRole("button", { name: "Réinitialiser" }));
  expect(JSON.parse(localStorage.getItem("coach.stats.filters")!)).toEqual({ choice: { kind: "12m" }, sport: "all", metric: "hours" });
});

const chartClick = (label: RegExp, detail: { dataIndex: number; data?: unknown }) =>
  screen.getByRole("img", { name: label }).dispatchEvent(new CustomEvent("echartclick", { detail: { name: "", ...detail } }));

test("clicking a month bar, then a week bar, narrows the period", async () => {
  render(Stats, { tab: "load", history: null, onimport: () => {} });
  await screen.findByRole("img", { name: /^Volume par mois/ });
  // 12 derniers mois → barres mensuelles depuis 2025-10 ; index 8 = juin 2026
  chartClick(/^Volume par mois/, { dataIndex: 8 });
  expect(await screen.findByText(/Du 1 juin 2026 au 30 juin 2026/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Personnalisée" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText(/· 1 séance$/)).toBeInTheDocument();
  // 30 jours → barres hebdomadaires depuis le lundi 1er juin ; index 2 = semaine du 15 juin
  chartClick(/^Volume par semaine/, { dataIndex: 2 });
  expect(await screen.findByText(/Du 15 juin 2026 au 21 juin 2026/)).toBeInTheDocument();
});

test("clicking a calendar day narrows the period to that day", async () => {
  render(Stats, { history: null, onimport: () => {} });
  await kpi("Séances");
  chartClick(/^Calendrier des séances/, { dataIndex: 0, data: ["2026-10-01", 50] });
  expect(await screen.findByText(/Le 1 oct\. 2026/)).toBeInTheDocument();
  expect((await kpi("Séances")).getByText("1")).toBeInTheDocument();
});

test("volume shows the empty state when the metric has no data", async () => {
  activities = [{ ...ACTS[2], family: "strength", distance_m: null }];
  render(Stats, { tab: "load", history: null, onimport: () => {} });
  expect(await screen.findByRole("img", { name: /^Volume par/ })).toBeInTheDocument();
  await fireEvent.click(screen.getByRole("button", { name: "Km" }));
  expect(screen.queryByRole("img", { name: /^Volume par/ })).toBeNull();
  expect(screen.getAllByText("Pas assez de données sur cette période")).toHaveLength(1);
});

// ---- Course à pied, records, compétitions ----

const NO_RACE: RaceInfo = {
  name: null, official_time_s: null, overall_rank: null, overall_total: null,
  category: null, category_rank: null, category_total: null,
};
const RACE: StatActivity = { ...act(4, "2026-09-20", "run", 2520, 10000), name: "10 km de Rennes", race: { ...NO_RACE } };

const section = async (title: RegExp) =>
  within((await screen.findByRole("heading", { name: title })).closest("section") as HTMLElement);

async function openRaceEditor() {
  activities = [...ACTS, RACE];
  render(Stats, { tab: "races", history: null, onimport: () => {} });
  const races = await section(/^Compétitions/);
  expect(races.getByText("42:00")).toBeInTheDocument(); // temps montre avant saisie
  await fireEvent.click(races.getByRole("button", { name: /Modifier/ }));
  return within(screen.getByRole("dialog"));
}

test("sport vélo mémorisé : la Progression montre la course, sans choix du sport ni perte du filtre", async () => {
  localStorage.setItem("coach.stats.filters", JSON.stringify({ choice: { kind: "12m" }, sport: "bike", metric: "hours" }));
  const view = render(Stats, { tab: "progress", history: null, onimport: () => {} });
  expect(await screen.findByRole("img", { name: /^Efficacité aérobie/ })).toBeInTheDocument();
  expect(screen.queryByLabelText("Sport")).toBeNull();
  await fireEvent.click(screen.getByRole("button", { name: "Tout" }));
  await fireEvent.click(screen.getByRole("button", { name: "Réinitialiser" }));
  expect(JSON.parse(localStorage.getItem("coach.stats.filters")!).sport).toBe("bike");
  await view.rerender({ tab: "overview" });
  expect(screen.getByLabelText("Sport")).toHaveValue("bike");
  expect((await kpi("Séances")).getByText("1")).toBeInTheDocument();
});

test("records table formats times and links to Garmin", async () => {
  records = [{ kind: "5k", value: 1234, garmin_activity_id: 987654, date: "2025-04-12" }];
  render(Stats, { tab: "races", history: null, onimport: () => {} });
  const rec = await section(/^Records/);
  expect(await rec.findByText("20:34")).toBeInTheDocument();
  expect(rec.getByText("4:07 /km")).toBeInTheDocument();
  const link = rec.getByRole("link", { name: /5 km/ });
  expect(link.getAttribute("href")).toContain("987654");
  expect(link).toHaveAttribute("target", "_blank");
  expect(link).toHaveAttribute("rel", "noopener");
});

test("records unavailable when the list is empty", async () => {
  render(Stats, { tab: "races", history: null, onimport: () => {} });
  expect(await (await section(/^Records/)).findByText("Records indisponibles")).toBeInTheDocument();
});

test("records unavailable when the request fails, not while loading", async () => {
  let fail: (r: Response) => void = () => {};
  const base = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (url, init) =>
    url === "/api/stats/records" ? new Promise<Response>((res) => (fail = res)) : base(url, init),
  );
  render(Stats, { tab: "races", history: null, onimport: () => {} });
  const rec = await section(/^Records/);
  expect(rec.queryByText("Records indisponibles")).toBeNull();
  expect(rec.getByText("Chargement des records…")).toBeInTheDocument();
  fail(new Response("{}", { status: 500 }));
  expect(await rec.findByText("Records indisponibles")).toBeInTheDocument();
});

test("compétitions affichées quel que soit le sport mémorisé", async () => {
  activities = [...ACTS, RACE];
  localStorage.setItem("coach.stats.filters", JSON.stringify({ choice: { kind: "12m" }, sport: "bike", metric: "hours" }));
  render(Stats, { tab: "races", history: null, onimport: () => {} });
  expect((await section(/^Compétitions/)).getByText("10 km de Rennes")).toBeInTheDocument();
});

test("a new race cannot be unmarked", async () => {
  render(Stats, { tab: "races", history: null, onimport: () => {} });
  const races = await section(/^Compétitions/);
  await fireEvent.click(races.getByRole("button", { name: "Ajouter une compétition" }));
  await fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Séance 3/ }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.queryByRole("button", { name: "Ce n'est pas une compétition" })).toBeNull();
});

test("a zero official time gets its own message", async () => {
  const dialog = await openRaceEditor();
  await fireEvent.input(dialog.getByLabelText(/Temps officiel/), { target: { value: "0:00:00" } });
  await fireEvent.click(dialog.getByRole("button", { name: "Enregistrer" }));
  expect(await dialog.findByText(/supérieur à 0/)).toBeInTheDocument();
});

test("race edit saves official time", async () => {
  const calls: { method: string; url: string; body: unknown }[] = [];
  write = (method, url, body) => {
    calls.push({ method, url, body });
    return new Response(JSON.stringify({ ...RACE, race: { ...NO_RACE, ...(body as object) } }), { status: 200 });
  };
  const dialog = await openRaceEditor();
  await fireEvent.input(dialog.getByLabelText(/Temps officiel/), { target: { value: "0:41:30" } });
  await fireEvent.click(dialog.getByRole("button", { name: "Enregistrer" }));
  const races = await section(/^Compétitions/);
  expect(await races.findByText("41:30")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(calls).toHaveLength(1);
  expect(calls[0].method).toBe("PUT");
  expect(calls[0].url).toBe("/api/races/4");
  expect(calls[0].body).toMatchObject({ official_time_s: 2490 });
});

test("unmarking a race removes it from the list", async () => {
  const calls: string[] = [];
  write = (method, url) => {
    calls.push(`${method} ${url}`);
    return new Response(JSON.stringify({ status: "ok" }), { status: 200 });
  };
  const dialog = await openRaceEditor();
  await fireEvent.click(dialog.getByRole("button", { name: "Ce n'est pas une compétition" }));
  const races = await section(/^Compétitions/);
  await vi.waitFor(() => expect(races.queryByText("10 km de Rennes")).toBeNull());
  expect(calls).toEqual(["DELETE /api/races/4"]);
});

test("rank above total shows the API error", async () => {
  write = () =>
    new Response(
      JSON.stringify({ code: "invalid", detail: [{ loc: ["body"], msg: "Value error, Le classement dépasse le nombre de participants" }] }),
      { status: 422 },
    );
  const dialog = await openRaceEditor();
  await fireEvent.input(dialog.getByLabelText("Classement général"), { target: { value: "500" } });
  await fireEvent.input(dialog.getByLabelText("Participants"), { target: { value: "100" } });
  await fireEvent.click(dialog.getByRole("button", { name: "Enregistrer" }));
  expect(await dialog.findByText(/Le classement dépasse le nombre de participants/)).toBeInTheDocument();
  expect(screen.getByRole("dialog")).toBeInTheDocument();
});

test("adding a race lists run and trail activities, searchable", async () => {
  render(Stats, { tab: "races", history: null, onimport: () => {} });
  const races = await section(/^Compétitions/);
  await fireEvent.click(races.getByRole("button", { name: "Ajouter une compétition" }));
  const picker = within(screen.getByRole("dialog", { name: "Ajouter une compétition" }));
  expect(picker.getAllByRole("button", { name: /Séance [13]/ })).toHaveLength(2);
  expect(picker.queryByRole("button", { name: /Séance 2/ })).toBeNull(); // vélo
  await fireEvent.input(picker.getByLabelText("Rechercher"), { target: { value: "2024" } });
  expect(picker.getAllByRole("button", { name: /Séance/ })).toHaveLength(1);
  await fireEvent.click(picker.getByRole("button", { name: /Séance 1/ }));
  expect(screen.getByRole("dialog", { name: /Compétition/ })).toBeInTheDocument();
});

// ---- Cache ----

test("retour sur les statistiques : affichées sans attendre, gardées si la relecture échoue", async () => {
  records = [{ kind: "5k", value: 1234, garmin_activity_id: 987654, date: "2025-04-12" }];
  const first = render(Stats, { tab: "races", history: null, onimport: () => {} });
  expect(await (await section(/^Records/)).findByText("20:34")).toBeInTheDocument();
  first.unmount();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Base coupée" }), { status: 503 })));
  render(Stats, { tab: "races", history: null, onimport: () => {} });
  await Promise.resolve();
  expect(screen.getByRole("heading", { name: /^Compétitions/ })).toBeInTheDocument();
  expect(await screen.findByText("Base coupée")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /^Compétitions/ })).toBeInTheDocument();
  expect((await section(/^Records/)).getByText("20:34")).toBeInTheDocument();
});

test("compétition modifiée puis relecture : la valeur en cache ne la remplace pas", async () => {
  activities = [...ACTS, RACE];
  write = (_m, _u, body) => new Response(JSON.stringify({ ...RACE, race: { ...NO_RACE, ...(body as object) } }), { status: 200 });
  const view = render(Stats, { tab: "races", history: null, onimport: () => {}, version: 0 });
  const races = await section(/^Compétitions/);
  await fireEvent.click(races.getByRole("button", { name: /Modifier/ }));
  const dialog = within(screen.getByRole("dialog"));
  await fireEvent.input(dialog.getByLabelText(/Temps officiel/), { target: { value: "0:41:30" } });
  await fireEvent.click(dialog.getByRole("button", { name: "Enregistrer" }));
  expect(await races.findByText("41:30")).toBeInTheDocument();
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
  await view.rerender({ version: 1 });
  expect((await section(/^Compétitions/)).getByText("41:30")).toBeInTheDocument();
});

// ---- Sous-pages ----

const runs = (n: number, over: Partial<StatActivity> = {}) =>
  Array.from({ length: n }, (_, i) => ({
    ...act(100 + i, `2026-10-${String(i + 1).padStart(2, "0")}`, "run" as const, 3300, 10000),
    hr_zones_s: [2000, 800, 300, 100, 100], ...over,
  }));

test("Aperçu : ni volume, ni records, ni VO2max ; constats liés à leur sous-page", async () => {
  activities = [...runs(9), RACE];
  render(Stats, { history: null, onimport: () => {} });
  await kpi("Séances");
  for (const t of [/^Volume/, /^Records$/, /^VO2max/]) expect(screen.queryByRole("heading", { name: t })).toBeNull();
  const notes = within(screen.getByRole("list", { name: "Constats" }));
  const links = notes.getAllByRole("link");
  expect(links.length).toBeLessThanOrEqual(4);
  expect(notes.getByText(/Ton efficacité/).closest("a")).toHaveAttribute("href", "#/stats/progress");
  expect(notes.getByText(/Proche du 80\/20/).closest("a")).toHaveAttribute("href", "#/stats/intensity");
  expect(notes.getByText(/Dernière course : 10 km de Rennes/).closest("a")).toHaveAttribute("href", "#/stats/races");
});

test("Aperçu : aucun constat sans données", async () => {
  activities = [act(1, "2026-10-01", "bike", 3600, 20000)];
  render(Stats, { history: null, onimport: () => {} });
  await kpi("Séances");
  expect(screen.queryByRole("list", { name: "Constats" })).toBeNull();
});

test("Progression : FC à allure donnée, messages sans données", async () => {
  activities = runs(8);
  const view = render(Stats, { tab: "progress", history: null, onimport: () => {} });
  expect(await screen.findByText("Pas assez de sorties à cette allure")).toBeInTheDocument();
  expect(screen.getByText("Aucune course ou record de moins d'un an")).toBeInTheDocument();
  view.unmount();
  activities = runs(9);
  render(Stats, { tab: "progress", history: null, onimport: () => {}, version: 1 });
  expect(await screen.findByText("Autour de 5:30 /km, ta FC moyenne est stable (140 bpm).")).toBeInTheDocument();
});

test("Progression : le prédicteur ignore la période et cite sa référence", async () => {
  activities = [...ACTS, RACE];
  localStorage.setItem("coach.stats.filters", JSON.stringify({ choice: { kind: "custom", from: "2026-01-01", to: "2026-01-31" }, sport: "all", metric: "hours" }));
  render(Stats, { tab: "progress", history: null, onimport: () => {} });
  const p = within(await screen.findByRole("group", { name: "Prédicteur de temps" }));
  expect(p.getByText("42:00")).toBeInTheDocument();
  expect(p.getByText("ta référence, le 20 sept. 2026")).toBeInTheDocument();
  expect(p.getAllByText(/d'après 10 km en 42:00, 20 sept\. 2026/).length).toBe(3); // 5 km, semi, marathon
  expect(p.getByText("Marathon")).toBeInTheDocument();
  expect(
    screen.getByText("Formule de Riegel, depuis ta course ou ton record le plus récent (moins d'un an), quelle que soit la période"),
  ).toBeInTheDocument();
});

test("Intensité : facile, moyen, dur et source des zones", async () => {
  activities = runs(4);
  render(Stats, { tab: "intensity", history: null, onimport: () => {} });
  const g = within(await screen.findByRole("group", { name: "Facile, moyen, dur" }));
  expect(g.getByText(/Facile/)).toHaveTextContent("85 %");
  expect(g.getByText(/Moyen/)).toHaveTextContent("9 %");
  expect(g.getByText(/Dur/)).toHaveTextContent("6 %");
  expect(screen.getByText(/zones de la montre/)).toBeInTheDocument();
});

test("Intensité sans zones : message explicite", async () => {
  render(Stats, { tab: "intensity", history: null, onimport: () => {} });
  expect((await screen.findAllByText("Pas assez de données sur cette période")).length).toBeGreaterThan(0);
  expect(screen.queryByRole("img")).toBeNull();
});

test("bannières et premier import visibles sur une sous-page", async () => {
  const onimport = vi.fn();
  const view = render(Stats, { tab: "progress", onimport, history: { status: "error", imported: 3, error: "Import interrompu", total: 0, finished_at: null } });
  expect(await screen.findByText(/Import interrompu/)).toBeInTheDocument();
  await screen.findByRole("heading", { name: "VO2max" }); // lecture finie avant la suivante
  view.unmount();
  activities = [];
  render(Stats, { tab: "progress", version: 1, onimport, history: { status: "idle", imported: 0, error: null, total: 0, finished_at: null } });
  expect(await screen.findByRole("button", { name: "Importer mon historique Garmin" })).toBeInTheDocument();
});

// ---- Charge ----

const ZONES: Zones = { pace: null, hr: { Z1: [120, 134], Z5: [176, 190] }, source: ["karvonen"] };

/** Une séance d'1 h par jour jusqu'au 30 octobre 2026, vélo un jour sur deux. */
const daily = (n: number, over: Partial<StatActivity> = {}) =>
  Array.from({ length: n }, (_, i) => {
    const d = new Date(Date.UTC(2026, 9, 30 - i)).toISOString().slice(0, 10);
    return { ...act(500 + i, d, i % 2 ? ("bike" as const) : ("run" as const), 3600, 10000), ...over };
  });

const figures = () =>
  ["Forme", "Fatigue", "Fraîcheur", "ACWR"].map((n) => screen.getByRole("group", { name: n }).textContent);

test("Charge sans zones : message, volume toujours affiché", async () => {
  activities = daily(100);
  render(Stats, { tab: "load", history: null, onimport: () => {} });
  expect(await screen.findByText("Synchronise Garmin pour calculer ta charge")).toBeInTheDocument();
  expect(screen.getByRole("img", { name: /^Volume par/ })).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Forme" })).toBeNull();
});

test("Charge : forme et ACWR ne dépendent ni du sport ni de la période", async () => {
  zones.value = ZONES;
  activities = daily(500);
  const view = render(Stats, { tab: "load", history: null, onimport: () => {} });
  await screen.findByRole("group", { name: "Forme" });
  const before = figures();
  expect(before[3]).toContain("1");
  expect(screen.getByRole("img", { name: /^Forme, fatigue et fraîcheur/ })).toBeInTheDocument();
  expect(screen.getByText(/Le sport filtre le volume, pas la forme/)).toBeInTheDocument();
  expect(screen.getByText(/FC repos et max actuelles/)).toBeInTheDocument();
  await fireEvent.change(screen.getByLabelText("Sport"), { target: { value: "bike" } });
  expect(figures()).toEqual(before);
  view.unmount();
  // période passée : les chiffres restent ceux d'aujourd'hui, et le disent
  localStorage.setItem("coach.stats.filters", JSON.stringify({ choice: { kind: "custom", from: "2026-01-01", to: "2026-01-31" }, sport: "all", metric: "hours" }));
  render(Stats, { tab: "load", history: null, onimport: () => {} });
  await screen.findByText(/Du 1 janv\. 2026/);
  expect(figures()).toEqual(before);
  expect(screen.getByText("Forme d'aujourd'hui, quelle que soit la période")).toBeInTheDocument();
});

test("Charge : séances sans FC comptées, avertissement au-delà de 30 % de la durée", async () => {
  zones.value = ZONES;
  const acts = daily(100);
  activities = acts.map((a, i) => (i < 3 ? { ...a, avg_hr: null } : a));
  const view = render(Stats, { tab: "load", history: null, onimport: () => {} });
  expect(await screen.findByText(/3 séances sans FC/)).toBeInTheDocument();
  expect(screen.queryByText(/ta charge est sous-estimée/)).toBeNull();
  view.unmount();
  activities = acts.map((a, i) => (i < 20 ? { ...a, avg_hr: null } : a));
  render(Stats, { tab: "load", history: null, onimport: () => {}, version: 1 });
  expect(await screen.findByText(/20 séances sans FC/)).toHaveTextContent(/ta charge est sous-estimée/);
});

test("Charge : moins de 42 jours d'historique, pas de courbe ni de chiffre de forme", async () => {
  zones.value = ZONES;
  activities = daily(20);
  render(Stats, { tab: "load", history: null, onimport: () => {} });
  expect((await screen.findAllByText(/Pas assez d'historique/)).length).toBeGreaterThan(0);
  expect(screen.queryByRole("img", { name: /^Forme, fatigue/ })).toBeNull();
  expect(screen.queryByRole("group", { name: "Forme" })).toBeNull();
});

test("Charge : la variation hebdo suit le sport, pas la période", async () => {
  activities = daily(100);
  render(Stats, { tab: "load", history: null, onimport: () => {} });
  const all = (await screen.findByText(/Ta dernière semaine complète/)).textContent;
  await fireEvent.click(screen.getByRole("button", { name: "Personnalisée" }));
  await fireEvent.change(screen.getByLabelText("Au"), { target: { value: "2026-08-01" } });
  expect(screen.getByText(/Ta dernière semaine complète/).textContent).toBe(all);
  await fireEvent.change(screen.getByLabelText("Sport"), { target: { value: "bike" } });
  expect(screen.getByText(/Ta dernière semaine complète/).textContent).not.toBe(all);
});

test("Aperçu : constat de charge avec zones", async () => {
  zones.value = ZONES;
  activities = daily(100);
  render(Stats, { history: null, onimport: () => {} });
  const link = (await screen.findByText(/ta charge est équilibrée/)).closest("a");
  expect(link).toHaveAttribute("href", "#/stats/load");
});

test("trop de séances sans FC : aucun verdict de forme ni ACWR", async () => {
  zones.value = ZONES;
  activities = daily(200).map((a, i) => (i < 43 ? { ...a, avg_hr: null } : a));
  const view = render(Stats, { tab: "load", history: null, onimport: () => {} });
  expect(await screen.findByText(/ta charge est sous-estimée/)).toBeInTheDocument();
  expect(screen.queryByText(/fraîcheur, ta fatigue/)).toBeNull();
  expect(screen.queryByRole("group", { name: "ACWR" })).toBeNull();
  expect(screen.getByText("Trop de séances sans FC pour ce repère")).toBeInTheDocument();
  await view.rerender({ tab: "overview" });
  await kpi("Séances");
  expect(screen.queryByText(/fraîcheur, ta fatigue/)).toBeNull();
});

test("aucune séance avec FC : pas de chiffre de forme", async () => {
  zones.value = ZONES;
  activities = daily(100, { avg_hr: null });
  render(Stats, { tab: "load", history: null, onimport: () => {} });
  expect(await screen.findByText("Pas de FC dans tes séances : forme impossible à calculer")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Forme" })).toBeNull();
  expect(screen.queryByRole("img", { name: /^Forme, fatigue/ })).toBeNull();
});

test("Progression : records en cours de lecture, pas d'absence annoncée", async () => {
  const base = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (url, init) =>
    url === "/api/stats/records" ? new Promise<Response>(() => {}) : base(url, init),
  );
  render(Stats, { tab: "progress", history: null, onimport: () => {} });
  expect(await screen.findByText("Chargement des records…")).toBeInTheDocument();
  expect(screen.queryByText("Aucune course ou record de moins d'un an")).toBeNull();
});

// ---- Autres sports et calories ----

const crossfitAct = (id: number, date: string, kcal: number): StatActivity => ({
  ...act(id, date, "strength", 3600, 0), distance_m: null, type_key: "indoor_cardio", name: "Crossfit",
  avg_hr: 150, calories: kcal + 80, active_calories: kcal,
});

test("other sports tab: crossfit counted apart, running left out", async () => {
  activities = [
    { ...ACTS[2], calories: 700, active_calories: 600 },
    crossfitAct(10, "2026-10-06", 450),
    crossfitAct(11, "2026-10-08", 380),
  ];
  render(Stats, { tab: "sports", history: null, onimport: () => {} });
  expect((await kpi("Séances de crossfit")).getByText("2")).toBeInTheDocument();
  expect((await kpi("Heures hors course")).getByText("2")).toBeInTheDocument();
  expect(screen.getByText("Le crossfit fait 100 % de tes heures hors course.")).toBeInTheDocument();
  expect(screen.getByRole("img", { name: /^Heures par semaine|^Heures par mois/ })).toBeInTheDocument();
  expect(screen.getByText(/^Du .* · 2 séances$/)).toBeInTheDocument();
  // Choix du sport masqué : la page ne montre que les autres sports.
  expect(screen.queryByRole("combobox", { name: /Sport/ })).toBeNull();
  const table = within(screen.getByRole("table", { name: "Dernières séances" }));
  expect(table.getAllByText("Crossfit").length).toBeGreaterThan(0);
  expect(table.queryByText("Séance 3")).toBeNull();
});

test("calories tab: active calories totals and most demanding sessions", async () => {
  activities = [
    { ...ACTS[2], calories: 700, active_calories: 600 },
    crossfitAct(10, "2026-10-06", 450),
    { ...crossfitAct(11, "2026-10-08", 0), calories: null, active_calories: null },
  ];
  render(Stats, { tab: "calories", history: null, onimport: () => {} });
  expect((await kpi("Calories actives")).getByText(/1\s050/)).toBeInTheDocument();
  expect((await kpi("Moyenne par séance")).getByText("525")).toBeInTheDocument();
  const top = within(screen.getByRole("list", { name: "Séances les plus énergivores" }));
  expect(top.getAllByRole("listitem")[0]).toHaveTextContent("Séance 3");
  expect(screen.getByText(/1 séance sans calories/)).toBeInTheDocument();
});

function shoe(over: Partial<Shoe>): Shoe {
  return {
    uuid: "a", name: "Hoka Speedgoat", status: "active", first_use: "2026-08-25", distance_m: 318_700,
    max_distance_m: 344_600, alert_hidden_level: 0, alert_hidden_max_m: null, activities: [], ...over,
  };
}

test("onglet Chaussures : une carte par paire active, sans filtres", async () => {
  shoes = [
    shoe({}),
    shoe({ uuid: "r", name: "Asics Novablast 4", status: "retired", first_use: "2025-01-10", distance_m: 742_000,
           max_distance_m: null, activities: [{ date: "2025-10-10", distance_m: 1 }] }),
  ];
  render(Stats, { history: null, onimport: () => {}, tab: "shoes" });
  const card = within(await screen.findByRole("article", { name: "Hoka Speedgoat" }));
  expect(card.getByText("319 / 345 km")).toBeInTheDocument();
  expect(card.getByText("Pas utilisée récemment")).toBeInTheDocument();
  expect(screen.queryByRole("article", { name: "Asics Novablast 4" })).toBeNull();
  expect(within(screen.getByRole("table", { name: "Paires retirées" })).getByText("9 mois")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Période" })).toBeNull();
  expect(screen.getByText("Tes Hoka Speedgoat arrivent en fin de vie.")).toBeInTheDocument();
});

test("onglet Chaussures sans paire : explique comment les associer", async () => {
  render(Stats, { history: null, onimport: () => {}, tab: "shoes" });
  expect(await screen.findByText(
    "Associe tes chaussures à tes activités dans Garmin Connect : elles apparaîtront ici après la prochaine synchro.",
  )).toBeInTheDocument();
});

test("onglet Chaussures : seuil par défaut signalé, rythme et sorties", async () => {
  const acts = Array.from({ length: 4 }, (_, i) => ({ date: `2026-10-${String(20 + i * 2)}`, distance_m: 10_000 }));
  shoes = [shoe({ first_use: null, distance_m: 100_000, max_distance_m: null, activities: acts })];
  render(Stats, { history: null, onimport: () => {}, tab: "shoes" });
  const card = within(await screen.findByRole("article", { name: "Hoka Speedgoat" }));
  expect(card.getByText(/seuil par défaut/)).toBeInTheDocument();
  expect(card.getByText("100 / 700 km")).toBeInTheDocument();
  expect(card.getByText("20 km/sem. · 4 sorties")).toBeInTheDocument();
});
