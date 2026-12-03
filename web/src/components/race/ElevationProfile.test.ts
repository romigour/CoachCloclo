import { fireEvent, render, screen } from "@testing-library/svelte";
import { expect, test, vi } from "vitest";

vi.mock("../stats/EChart.svelte", () => import("../../test/EChartStub.svelte"));

import ElevationProfile from "./ElevationProfile.svelte";

const profile: [number, number][] = [[0, 50], [0.05, 52], [0.1, 55], [0.15, 53]];
const chart = () => screen.getByRole("img");

test("cursorKm venu de la carte pilote le point de profil le plus proche", () => {
  render(ElevationProfile, { profile, segments: [], stations: [], cursorKm: 0.11 });
  expect(chart().dataset.pointer).toBe(JSON.stringify({ seriesIndex: 0, dataIndex: 2 }));
});

test("sans cursorKm, aucun pilotage (page Course inchangée)", () => {
  render(ElevationProfile, { profile, segments: [], stations: [] });
  expect(chart().dataset.pointer).toBe("null");
});

test("le survol du graphique est relayé à onhover", async () => {
  const onhover = vi.fn();
  render(ElevationProfile, { profile, segments: [], stations: [], onhover });
  await fireEvent(chart(), new CustomEvent("echartaxis", { detail: 0.07 }));
  await fireEvent(chart(), new CustomEvent("echartaxis", { detail: null }));
  expect(onhover.mock.calls).toEqual([[0.07], [null]]);
});

test("ne re-pilote pas le curseur pendant un survol local", async () => {
  const { rerender } = render(ElevationProfile, { profile, segments: [], stations: [], onhover: () => {} });
  await fireEvent(chart(), new CustomEvent("echartaxis", { detail: 0.07 }));
  await rerender({ profile, segments: [], stations: [], cursorKm: 0.07, onhover: () => {} });
  expect(chart().dataset.pointer).toBe("null");
});

test("profil vide : pas d'erreur, pas de pilotage", () => {
  render(ElevationProfile, { profile: [], segments: [], stations: [], cursorKm: 1 });
  expect(chart().dataset.pointer).toBe("null");
});
