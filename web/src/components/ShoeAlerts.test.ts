import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Shoe } from "../lib/api";
import { pendingLoads } from "../lib/cache";
import ShoeAlerts from "./ShoeAlerts.svelte";

const speedgoat: Shoe = {
  uuid: "a", name: "Hoka Speedgoat", status: "active", first_use: "2026-08-25",
  distance_m: 318_700, max_distance_m: 344_600, alert_hidden_level: 0, alert_hidden_max_m: null, activities: [],
};

let shoes: Shoe[] = [];
/** Corps de la réponse à /api/stats/shoes ; par défaut `{ shoes }`. */
let shoesBody: (() => unknown) | null = null;
/** Réponse du POST de masquage ; `null` : erreur 500. */
let hidden: Shoe | null = null;
let posted: { url: string; body: unknown } | null = null;

beforeEach(() => {
  shoes = [];
  shoesBody = null;
  hidden = null;
  posted = null;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if ((init?.method ?? "GET") !== "GET") {
      posted = { url, body: JSON.parse(String(init?.body)) };
      return hidden
        ? new Response(JSON.stringify(hidden), { status: 200 })
        : new Response(JSON.stringify({ code: "internal", detail: "Échec du masquage" }), { status: 500 });
    }
    const body = url === "/api/stats/shoes" ? (shoesBody ? shoesBody() : { shoes }) : {};
    return new Response(JSON.stringify(body), { status: 200 });
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
});

test("bandeau pour une paire à 92 % de son seuil", async () => {
  shoes = [speedgoat];
  render(ShoeAlerts, { today: "2026-12-06" });
  expect(await screen.findByText("Tes Hoka Speedgoat : 319 / 345 km.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Voir mes chaussures" })).toHaveAttribute("href", "#/stats/shoes");
});

test("aucun bandeau sous 90 %", async () => {
  shoes = [{ ...speedgoat, distance_m: 200_000 }];
  render(ShoeAlerts, { today: "2026-12-06" });
  await pendingLoads();
  expect(screen.queryByRole("button", { name: "Masquer" })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
});

test("Masquer enregistre le niveau et retire le bandeau", async () => {
  shoes = [speedgoat];
  hidden = { ...speedgoat, alert_hidden_level: 1, alert_hidden_max_m: 344_600 }; // réponse du POST
  render(ShoeAlerts, { today: "2026-12-06" });
  await fireEvent.click(await screen.findByRole("button", { name: "Masquer" }));
  expect(posted).toEqual({ url: "/api/shoes/a/hide", body: { level: 1 } });
  await waitFor(() => expect(screen.queryByText(/Hoka Speedgoat/)).toBeNull());
});

test("échec du masquage : le bandeau reste et l'erreur s'affiche", async () => {
  shoes = [speedgoat];
  render(ShoeAlerts, { today: "2026-12-06" });
  await fireEvent.click(await screen.findByRole("button", { name: "Masquer" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Échec du masquage");
  expect(screen.getByText("Tes Hoka Speedgoat : 319 / 345 km.")).toBeInTheDocument();
});

test("réponse sans liste (ancien serveur) : rien, sans erreur", async () => {
  shoesBody = () => ({});
  render(ShoeAlerts, { today: "2026-12-06" });
  await pendingLoads();
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("une nouvelle version relit les paires", async () => {
  const { rerender } = render(ShoeAlerts, { today: "2026-12-06", version: 0 });
  await pendingLoads();
  expect(screen.queryByRole("status")).toBeNull();
  shoes = [speedgoat];
  await rerender({ today: "2026-12-06", version: 1 });
  expect(await screen.findByText("Tes Hoka Speedgoat : 319 / 345 km.")).toBeInTheDocument();
});
