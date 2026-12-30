import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import { afterEach, expect, test, vi } from "vitest";
import PlanSettingsDialog from "./PlanSettingsDialog.svelte";
import type { Cycle } from "../lib/api";

afterEach(() => vi.unstubAllGlobals());

const cycle: Cycle = {
  id: 2, status: "active", plan_start: "2027-01-04", end_date: "2027-03-01", sessions_per_week: 4,
  available_days: ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"], long_run_day: "dimanche",
  include_bike: false, plan_accepted: true, needs_generation: false, adjust_due: false,
};

function mock(status = 200, body: unknown = { cycle, proposal_id: 9 }) {
  const f = vi.fn(async () => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", f);
  return f;
}
const patchCall = (f: ReturnType<typeof mock>) =>
  f.mock.calls.find((c) => ((c as unknown as [string, RequestInit])[1]).method === "PATCH") as unknown as [string, RequestInit];

const open = (props = {}) => render(PlanSettingsDialog, { cycle, ...props });

test("enregistre les jours et le vélo puis appelle onsaved avec l'id de proposition", async () => {
  const f = mock();
  const onsaved = vi.fn();
  open({ onsaved });
  expect(screen.getByRole("dialog", { name: "Réglages du plan" })).toBeVisible();
  const save = screen.getByRole("button", { name: "Enregistrer" });
  expect(save).toBeDisabled(); // rien n'a changé
  await fireEvent.click(screen.getByRole("checkbox", { name: "Lundi" }));
  await fireEvent.click(screen.getByRole("checkbox", { name: /Inclure du vélo/ }));
  await fireEvent.click(save);
  await waitFor(() => expect(onsaved).toHaveBeenCalledWith(9));
  const [url, init] = patchCall(f);
  expect(url).toBe("/api/cycle");
  expect(JSON.parse(init.body as string)).toEqual({
    available_days: ["mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"],
    include_bike: true,
  });
});

test("choisir Aucun envoie un jour de sortie longue vide", async () => {
  const f = mock();
  const onsaved = vi.fn();
  open({ onsaved });
  await fireEvent.change(screen.getByLabelText("Jour de la sortie longue"), { target: { value: "" } });
  await fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
  await waitFor(() => expect(onsaved).toHaveBeenCalled());
  expect(JSON.parse(patchCall(f)[1].body as string)).toEqual({ long_run_day: "" });
});

test("refuse moins de jours que de séances par semaine", async () => {
  open();
  for (const d of ["Lundi", "Mardi", "Mercredi", "Jeudi"]) await fireEvent.click(screen.getByRole("checkbox", { name: d }));
  expect(screen.getByText("Coche au moins 4 jours")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Enregistrer" })).toBeDisabled();
});

test("garde le dialogue ouvert avec l'erreur en cas d'échec", async () => {
  mock(422, { detail: "Aucune modification" });
  const onsaved = vi.fn();
  open({ onsaved });
  await fireEvent.click(screen.getByRole("checkbox", { name: /Inclure du vélo/ }));
  await fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
  expect(await screen.findByText("Aucune modification")).toBeVisible();
  expect(onsaved).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog")).toBeVisible();
});

test("Annuler ferme sans rien envoyer", async () => {
  const f = mock();
  const onclose = vi.fn();
  open({ onclose });
  await fireEvent.click(screen.getByRole("button", { name: "Annuler" }));
  expect(onclose).toHaveBeenCalled();
  expect(f).not.toHaveBeenCalled();
});

const WARNING =
  "Changer le nombre de séances recalcule la suite du plan à partir de cette semaine ; tu devras le valider à nouveau.";

test("changer le nombre de séances avertit, l'envoie et passe null à onsaved après régénération", async () => {
  const f = mock(200, { cycle: { ...cycle, sessions_per_week: 5 }, proposal_id: null, regenerated: true });
  const onsaved = vi.fn();
  open({ onsaved });
  expect(screen.getByRole("radio", { name: "4" })).toBeChecked();
  expect(screen.queryByText(WARNING)).toBeNull();
  await fireEvent.click(screen.getByRole("radio", { name: "5" }));
  expect(screen.getByText(WARNING)).toBeVisible();
  await fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
  await waitFor(() => expect(onsaved).toHaveBeenCalledWith(null));
  expect(JSON.parse(patchCall(f)[1].body as string)).toEqual({ sessions_per_week: 5 });
});

test("revenir au nombre de départ retire l'avertissement et désactive Enregistrer", async () => {
  open();
  await fireEvent.click(screen.getByRole("radio", { name: "5" }));
  await fireEvent.click(screen.getByRole("radio", { name: "4" }));
  expect(screen.queryByText(WARNING)).toBeNull();
  expect(screen.getByRole("button", { name: "Enregistrer" })).toBeDisabled();
});

test("le nombre choisi fixe le minimum de jours", async () => {
  open();
  for (const d of ["Lundi", "Mardi"]) await fireEvent.click(screen.getByRole("checkbox", { name: d })); // 5 jours
  await fireEvent.click(screen.getByRole("radio", { name: "6" }));
  expect(screen.getByText("Coche au moins 6 jours")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Enregistrer" })).toBeDisabled();
});

test("un échec de la régénération ferme le dialogue via onfailed (réglages déjà enregistrés)", async () => {
  mock(502, { code: "llm_error", detail: "Claude indisponible" });
  const onsaved = vi.fn();
  const onfailed = vi.fn();
  open({ onsaved, onfailed });
  await fireEvent.click(screen.getByRole("radio", { name: "5" }));
  await fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
  await waitFor(() => expect(onfailed).toHaveBeenCalled());
  expect(onsaved).not.toHaveBeenCalled();
  expect(screen.queryByText("Claude indisponible")).toBeNull(); // affichée par la page, pas par le dialogue
});

test("un refus du serveur (422) garde le dialogue ouvert même si le nombre change", async () => {
  mock(422, { detail: "Il faut au moins 5 jours possibles pour 5 séances par semaine" });
  const onfailed = vi.fn();
  open({ onfailed });
  await fireEvent.click(screen.getByRole("radio", { name: "5" }));
  await fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
  expect(await screen.findByText(/au moins 5 jours possibles/)).toBeVisible();
  expect(onfailed).not.toHaveBeenCalled();
});

test("une génération déjà en cours : rien n'est enregistré, l'erreur reste dans la fenêtre", async () => {
  mock(409, { code: "generating", detail: "Un plan est déjà en cours de génération" });
  const onfailed = vi.fn();
  open({ onfailed });
  await fireEvent.click(screen.getByRole("radio", { name: "5" }));
  await fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
  expect(await screen.findByText("Un plan est déjà en cours de génération")).toBeVisible();
  expect(onfailed).not.toHaveBeenCalled();
});
