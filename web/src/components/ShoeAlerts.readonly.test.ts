import { render, screen } from "@testing-library/svelte";
import { expect, test, vi } from "vitest";
import { api, type Shoe } from "../lib/api";
import ShoeAlerts from "./ShoeAlerts.svelte";

vi.mock("../lib/mode", () => ({ READONLY: true }));

const speedgoat: Shoe = {
  uuid: "a", name: "Hoka Speedgoat", status: "active", first_use: "2026-08-25",
  distance_m: 318_700, max_distance_m: 344_600, alert_hidden_level: 0, alert_hidden_max_m: null, activities: [],
};

test("lecture seule : le bandeau, sans bouton Masquer", async () => {
  vi.spyOn(api, "statsShoes").mockResolvedValue({ shoes: [speedgoat] });
  render(ShoeAlerts, { today: "2026-12-06" });
  expect(await screen.findByText("Tes Hoka Speedgoat : 319 / 345 km.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Voir mes chaussures" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Masquer" })).toBeNull();
});
