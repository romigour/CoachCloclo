import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { PackJob, PackView, PacksPage } from "../lib/api";

vi.mock("../components/parcours/PacksMap.svelte", () => import("../test/PacksMapStub.svelte"));

import Packs from "./Packs.svelte";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function pack(id: string, nom: string, status: PackView["status"], over: Partial<PackView> = {}): PackView {
  return {
    id, nom, status, bbox: [48.55, 5.98, 48.82, 6.38], centre: [48.69, 6.18], cote_km: 30,
    taille: 23_800_000, cree_le: "2026-06-01", refuse: false, installe: true, ...over,
  };
}

const PACKS: PackView[] = [
  pack("nancy-2026-06", "Nancy", "installed"),
  pack("metz-2026-06", "Metz", "update", { centre: [49.12, 6.18] }),
  pack("strasbourg-2026-11", "Strasbourg", "available", { taille: 31_000_000 }),
  pack("epinal-2026-12", "Épinal", "local", { cote_km: 20 }),
  pack("mulhouse-2026-12", "Mulhouse", "published"),
];

const running = (kind: PackJob["kind"], pack_nom: string, detail: string | null): PackJob => ({
  id: "k1", kind, pack_nom, status: "running", detail, error: null,
});

let page: PacksPage;
/** Réponses successives de GET /api/parcours/packs/job (la dernière est répétée). */
let jobs: (PackJob | null)[] = [];
let removeReply: () => Response = () => json({ status: "removed" });
let geocode: (q: string) => Response = () => json([]);
const calls: { url: string; method: string; body: unknown }[] = [];

beforeEach(() => {
  vi.useFakeTimers();
  calls.length = 0;
  page = { packs: PACKS, catalogue_at: "2026-12-02T09:30:00+00:00", job: null };
  jobs = [null];
  removeReply = () => json({ status: "removed" });
  geocode = () => json([]);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.startsWith("/api/parcours/packs?") || url === "/api/parcours/packs") return json(page);
    if (url === "/api/parcours/packs/job" && method === "GET") {
      const next = jobs.length > 1 ? jobs.shift()! : jobs[0];
      return next ? json(next) : json({ code: "not_found", detail: "Aucune tâche" }, 404);
    }
    if (url === "/api/parcours/packs/job" && method === "DELETE") return json({ status: "cancelling" });
    if (url.endsWith("/install") && method === "POST") return json({ id: "k1" }, 202);
    if (url === "/api/parcours/packs/build" && method === "POST") return json({ id: "k1" }, 202);
    if (url.endsWith("/proposal")) return json({ url: "https://github.com/x/y/new/master?filename=cartes/packs/epinal.toml", toml: "" });
    if (url.startsWith("/api/parcours/packs/") && method === "DELETE") return removeReply();
    if (url.startsWith("/api/parcours/geocode")) return geocode(new URL(url, "http://x").searchParams.get("q") ?? "");
    return json({}, 404);
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const flush = () => vi.advanceTimersByTimeAsync(0);
const tab = (name: RegExp) => screen.getByRole("tab", { name });
const packsReads = () => calls.filter((c) => c.method === "GET" && c.url.startsWith("/api/parcours/packs") && !c.url.includes("/job")).length;
const row = (nom: string) => screen.getByRole("button", { name: new RegExp(`^${nom}`) });

test("les onglets affichent leurs compteurs ; Installés liste Nancy à jour et Metz à mettre à jour", async () => {
  render(Packs);
  await flush();
  expect(tab(/Installés/)).toHaveTextContent("2");
  expect(tab(/Disponibles/)).toHaveTextContent("1");
  expect(tab(/Mes packs/)).toHaveTextContent("2");
  expect(tab(/Installés/)).toHaveAttribute("aria-selected", "true");
  expect(row("Nancy")).toHaveTextContent("À jour");
  expect(row("Nancy")).toHaveTextContent("30 × 30 km · 23,8 Mo");
  expect(row("Metz")).toHaveTextContent("Mise à jour");
  expect(screen.queryByRole("button", { name: /^Strasbourg/ })).toBeNull();
  expect(screen.getByRole("link", { name: "← Parcours" })).toHaveAttribute("href", "#/parcours");
  expect(screen.getByTestId("packs-map").dataset.selected).toBe("nancy-2026-06");
  // détail du pack choisi
  expect(screen.getByText("Zone couverte").nextElementSibling).toHaveTextContent("30 × 30 km");
  expect(screen.getByText("Centre").nextElementSibling).toHaveTextContent("48,69° N · 6,18° E");
});

test("« Mettre à jour » installe depuis la ligne installée", async () => {
  render(Packs);
  await flush();
  await fireEvent.click(row("Metz"));
  await fireEvent.click(screen.getByRole("button", { name: "Mettre à jour" }));
  await flush();
  expect(calls.some((c) => c.url === "/api/parcours/packs/metz-2026-06/install" && c.method === "POST")).toBe(true);
});

test("Supprimer du poste : la case « ne plus l'installer » envoie refuser=1 puis recharge la liste", async () => {
  render(Packs);
  await flush();
  await fireEvent.click(row("Metz"));
  await fireEvent.click(screen.getByRole("button", { name: "Supprimer du poste" }));
  const dialog = screen.getByRole("dialog", { name: /Supprimer le pack Metz/ });
  await fireEvent.click(within(dialog).getByLabelText("Ne plus l'installer automatiquement quand je génère dans cette zone"));
  const before = packsReads();
  await fireEvent.click(within(dialog).getByRole("button", { name: "Supprimer du poste" }));
  await flush();
  expect(calls.some((c) => c.url === "/api/parcours/packs/metz-2026-06?refuser=1" && c.method === "DELETE")).toBe(true);
  expect(packsReads()).toBe(before + 1);
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("Supprimer sans cocher la case : pas de refus ; Annuler ferme la boîte", async () => {
  render(Packs);
  await flush();
  await fireEvent.click(screen.getByRole("button", { name: "Supprimer du poste" }));
  await fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Annuler" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  await fireEvent.click(screen.getByRole("button", { name: "Supprimer du poste" }));
  await fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Supprimer du poste" }));
  await flush();
  expect(calls.some((c) => c.url === "/api/parcours/packs/nancy-2026-06" && c.method === "DELETE")).toBe(true);
});

test("erreur 422 sur la suppression : message de l'API en alerte", async () => {
  removeReply = () => json({ code: "parcours", detail: "Une génération est en cours : réessaie quand elle sera finie." }, 422);
  render(Packs);
  await flush();
  await fireEvent.click(screen.getByRole("button", { name: "Supprimer du poste" }));
  const dialog = screen.getByRole("dialog");
  await fireEvent.click(within(dialog).getByRole("button", { name: "Supprimer du poste" }));
  await flush();
  expect(screen.getByRole("alert")).toHaveTextContent("Une génération est en cours : réessaie quand elle sera finie.");
  expect(screen.getByRole("dialog")).toBeInTheDocument();
});

test("Disponibles : Installer, progression sur la ligne, Annuler", async () => {
  jobs = [running("install", "Strasbourg", "Téléchargement (1/3)"), running("install", "Strasbourg", "Téléchargement (2/3)"),
    { ...running("install", "Strasbourg", null), status: "cancelled" }];
  render(Packs);
  await flush();
  await fireEvent.click(tab(/Disponibles/));
  expect(screen.getByText(/^Catalogue lu le/)).toBeInTheDocument();
  expect(row("Strasbourg")).toHaveTextContent("Disponible");
  await fireEvent.click(screen.getByRole("button", { name: "Installer" }));
  await flush();
  expect(calls.some((c) => c.url === "/api/parcours/packs/strasbourg-2026-11/install" && c.method === "POST")).toBe(true);
  expect(screen.getByText("Téléchargement (1/3)")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(1000);
  expect(screen.getByText("Téléchargement (2/3)")).toBeInTheDocument();
  const before = packsReads();
  await fireEvent.click(screen.getByRole("button", { name: "Annuler" }));
  await flush();
  expect(calls.some((c) => c.url === "/api/parcours/packs/job" && c.method === "DELETE")).toBe(true);
  await vi.advanceTimersByTimeAsync(1000);
  expect(screen.queryByText("Téléchargement (2/3)")).toBeNull();
  expect(packsReads()).toBe(before + 1); // fin de la tâche : la liste est relue
  const reads = calls.length;
  await vi.advanceTimersByTimeAsync(5000);
  expect(calls.length).toBe(reads); // plus de sondage
});

test("une installation déjà en cours à l'ouverture est suivie", async () => {
  page = { ...page, job: running("install", "Strasbourg", "Téléchargement (1/3)") };
  jobs = [running("install", "Strasbourg", "Altitude")];
  render(Packs);
  await flush();
  await fireEvent.click(tab(/Disponibles/));
  expect(screen.getByText("Téléchargement (1/3)")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(1000);
  expect(screen.getByText("Altitude")).toBeInTheDocument();
});

test("catalogue indisponible", async () => {
  page = { ...page, catalogue_at: null };
  render(Packs);
  await flush();
  await fireEvent.click(tab(/Disponibles/));
  expect(screen.getByText("Catalogue indisponible")).toBeInTheDocument();
});

test("« Actualiser le catalogue » relit avec refresh=1", async () => {
  render(Packs);
  await flush();
  await fireEvent.click(screen.getByRole("button", { name: "Actualiser le catalogue" }));
  await flush();
  expect(calls.some((c) => c.url === "/api/parcours/packs?refresh=1" && c.method === "GET")).toBe(true);
});

test("Créer un pack : lieu géocodé, côté 20 km, construction suivie", async () => {
  geocode = () => json([{ name: "Épinal, Vosges, Grand Est, France", lat: 48.1724, lon: 6.4496 }]);
  jobs = [running("build", "Epinal", "Téléchargement des chemins (3/9)"), { ...running("build", "Epinal", null), status: "done" }];
  render(Packs);
  await flush();
  await fireEvent.click(screen.getByRole("button", { name: "Créer un pack" }));
  expect(tab(/Mes packs/)).toHaveAttribute("aria-selected", "true");
  const build = screen.getByRole("button", { name: "Construire le pack" });
  expect(build).toBeDisabled();
  await fireEvent.input(screen.getByLabelText("Ville ou lieu"), { target: { value: "Épinal" } });
  await fireEvent.click(screen.getByRole("button", { name: "Rechercher" }));
  await flush();
  await fireEvent.click(screen.getByRole("button", { name: "Épinal, Vosges, Grand Est, France" }));
  expect(screen.getByLabelText("Nom du pack")).toHaveValue("epinal");
  expect(screen.getByTestId("packs-map").dataset.pick).toBe(JSON.stringify({ centre: { lat: 48.1724, lon: 6.4496 }, coteKm: 30 }));
  expect(screen.getByRole("button", { name: "30 km" })).toHaveAttribute("aria-pressed", "true");
  await fireEvent.click(screen.getByRole("button", { name: "20 km" }));
  expect(screen.getByRole("button", { name: "20 km" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: "30 km" })).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByText("≈ 11 Mo")).toBeInTheDocument();
  await fireEvent.click(build);
  await flush();
  expect(calls.find((c) => c.url === "/api/parcours/packs/build")?.body).toEqual({ nom: "epinal", lat: 48.1724, lon: 6.4496, cote_km: 20 });
  expect(screen.getByText("Téléchargement des chemins (3/9)")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Annuler" })).toBeInTheDocument();
  const before = packsReads();
  await vi.advanceTimersByTimeAsync(1000);
  expect(screen.queryByText("Téléchargement des chemins (3/9)")).toBeNull();
  expect(packsReads()).toBe(before + 1);
});

test("Créer un pack : un clic sur la carte place le centre", async () => {
  render(Packs);
  await flush();
  await fireEvent.click(screen.getByRole("button", { name: "Créer un pack" }));
  await fireEvent.input(screen.getByLabelText("Nom du pack"), { target: { value: "vittel" } });
  await fireEvent(screen.getByTestId("packs-map"), new CustomEvent("mapclick", { detail: { lat: 48.2, lon: 5.94 } }));
  await fireEvent.click(screen.getByRole("button", { name: "Construire le pack" }));
  await flush();
  expect(calls.find((c) => c.url === "/api/parcours/packs/build")?.body).toEqual({ nom: "vittel", lat: 48.2, lon: 5.94, cote_km: 30 });
});

test("Mes packs : Proposer sur GitHub ouvre la page ; un pack publié n'a pas de bouton Proposer", async () => {
  const open = vi.fn(() => null);
  vi.stubGlobal("open", open);
  render(Packs);
  await flush();
  await fireEvent.click(tab(/Mes packs/));
  expect(row("Épinal")).toHaveTextContent("Local · non publié");
  expect(screen.getByText("GitHub s'ouvre avec le fichier déjà rempli")).toBeInTheDocument();
  await fireEvent.click(screen.getByRole("button", { name: "Proposer sur GitHub" }));
  await flush();
  expect(calls.some((c) => c.url === "/api/parcours/packs/epinal-2026-12/proposal" && c.method === "GET")).toBe(true);
  expect(open).toHaveBeenCalledWith("https://github.com/x/y/new/master?filename=cartes/packs/epinal.toml", "_blank", "noopener");
  await fireEvent.click(row("Mulhouse"));
  expect(row("Mulhouse")).toHaveTextContent("Publié");
  expect(screen.queryByRole("button", { name: "Proposer sur GitHub" })).toBeNull();
  expect(screen.queryByText("GitHub s'ouvre avec le fichier déjà rempli")).toBeNull();
});

test("Mes packs : un pack local non installé (cache vidé) propose « Installer »", async () => {
  page = { ...page, packs: [pack("epinal-2026-12", "Épinal", "local", { installe: false, cote_km: 20 })] };
  render(Packs);
  await flush();
  expect(tab(/Installés/)).toHaveTextContent("0");
  await fireEvent.click(tab(/Mes packs/));
  expect(row("Épinal")).toHaveTextContent("Local · non publié");
  await fireEvent.click(screen.getByRole("button", { name: "Installer" }));
  await flush();
  expect(calls.some((c) => c.url === "/api/parcours/packs/epinal-2026-12/install" && c.method === "POST")).toBe(true);
});

test("Mes packs : un pack local installé n'a pas de bouton Installer", async () => {
  render(Packs);
  await flush();
  await fireEvent.click(tab(/Mes packs/));
  expect(screen.queryByRole("button", { name: "Installer" })).toBeNull();
});

test("pack ancien sans emprise connue : ni zone ni centre", async () => {
  page = { ...page, packs: [{ ...pack("vieux", "Pack vieux", "installed"), bbox: null, centre: null, cote_km: null, taille: 0 }] };
  render(Packs);
  await flush();
  expect(row("Pack vieux")).toBeInTheDocument();
  expect(screen.queryByText("Zone couverte")).toBeNull();
  expect(screen.queryByText("Centre")).toBeNull();
  expect(screen.getByRole("button", { name: "Supprimer du poste" })).toBeInTheDocument();
});

test("échec de lecture de la liste : message en alerte", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ code: "server", detail: "Erreur serveur" }, 500)));
  render(Packs);
  await flush();
  expect(screen.getByRole("alert")).toHaveTextContent("Erreur serveur");
});
