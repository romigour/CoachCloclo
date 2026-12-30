import { fireEvent, render, screen } from "@testing-library/svelte";
import { expect, test, vi } from "vitest";
import Sidebar from "./Sidebar.svelte";
import type { GarminState, Status } from "../lib/api";

const status = { pending_proposal_id: null, next_goal: null } as Status;
const show = (garmin: GarminState) => render(Sidebar, { route: "week", status, garmin });

test("Garmin en cours de vérification : ni bouton ni lien", () => {
  show("checking");
  expect(screen.getByText("Vérification de Garmin…")).toBeVisible();
  const box = document.querySelector(".garmin-box")!;
  expect(box.querySelector("button, a")).toBeNull();
  expect(box.querySelector(".dot.ok, .dot.ko")).toBeNull();
});

test.each([
  ["ok", "Garmin connecté", "button"],
  ["auth_required", "Connexion Garmin requise", "a"],
  ["unavailable", "Garmin indisponible", "button"],
] as const)("état %s", (garmin, label, control) => {
  show(garmin);
  expect(screen.getByText(label)).toBeVisible();
  expect(document.querySelector(`.garmin-box ${control}`)).not.toBeNull();
});

test("Garmin en panne : on réessaie, sans proposer de se reconnecter", async () => {
  const onretry = vi.fn();
  render(Sidebar, { route: "week", status, garmin: "unavailable", onretry });
  expect(screen.queryByRole("link", { name: "Se connecter" })).toBeNull();
  await fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
  expect(onretry).toHaveBeenCalledOnce();
});

test("connecté : bouton icône dans l'en-tête, nommé Synchroniser", () => {
  render(Sidebar, { route: "week", status, garmin: "ok", lastSync: new Date(2026, 10, 28, 15, 5) });
  const button = screen.getByRole("button", { name: "Synchroniser" });
  expect(button.textContent?.trim()).toBe("");
  expect(button.getAttribute("title")).toBe("Synchroniser");
  expect(button.closest(".garmin-head")).not.toBeNull();
  expect(screen.getByText("Dernière synchro à 15:05")).toBeVisible();
});

test("synchro en cours : nom, désactivé, icône qui tourne", () => {
  render(Sidebar, { route: "week", status, garmin: "ok", syncing: true });
  const button = screen.getByRole("button", { name: "Synchronisation…" });
  expect(button).toBeDisabled();
  expect(button.getAttribute("aria-busy")).toBe("true");
  expect(button.classList.contains("spinning")).toBe(true);
});

test("le menu Parcours apparaît hors lecture seule, après Statistiques", () => {
  render(Sidebar, { route: "parcours", status: null });
  const link = screen.getByRole("link", { name: "Parcours" });
  expect(link).toHaveAttribute("href", "#/parcours");
  expect(link).toHaveAttribute("aria-current", "page");
  const hrefs = [...document.querySelectorAll(".nav a")].map((a) => a.getAttribute("href"));
  expect(hrefs.indexOf("#/parcours")).toBe(hrefs.indexOf("#/stats") + 1);
});

test("le menu Parcours reste actif sur la page des packs de cartes", () => {
  render(Sidebar, { route: "packs", status: null });
  expect(screen.getByRole("link", { name: "Parcours" })).toHaveClass("active");
});

test("logo servi sous la base du build (GitHub Pages pour le mobile)", () => {
  show("ok");
  const logo = document.querySelector(".brand-mark")!;
  expect(logo.getAttribute("src")).toBe(`${import.meta.env.BASE_URL}logo.svg`);
});

test("onglets du téléphone : libellés courts pour les longs, nom accessible complet", () => {
  render(Sidebar, { route: "week", status });
  for (const [name, short] of [["Ma semaine", "Semaine"], ["Statistiques", "Stats"]]) {
    const link = screen.getByRole("link", { name });
    const label = link.querySelector(".nav-short");
    expect(label?.textContent).toBe(short);
    expect(label).toHaveAttribute("aria-hidden", "true");
    expect(link.querySelector(".nav-long")?.textContent).toBe(name);
  }
});

test("le Programme a son propre lien, actif sur sa page", () => {
  render(Sidebar, { route: "program", status });
  const link = screen.getByRole("link", { name: "Programme" });
  expect(link).toHaveAttribute("href", "#/program");
  expect(link).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "Ma semaine" })).not.toHaveClass("active");
});
