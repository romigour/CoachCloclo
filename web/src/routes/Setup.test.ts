import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import Setup from "./Setup.svelte";
import type { SettingsView } from "../lib/api";

let settings: SettingsView;
let saved: Record<string, unknown>[];

beforeEach(() => {
  settings = { llm_mode: "cli", anthropic_model: null, default_model: "claude-sonnet-5-6", has_api_key: false };
  saved = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      let body: unknown = {};
      if (url === "/api/settings") {
        if (init?.method === "PUT") {
          const sent = JSON.parse(String(init.body));
          saved.push(sent);
          settings = { ...settings, llm_mode: sent.llm_mode, anthropic_model: sent.anthropic_model || null };
        }
        body = settings;
      } else if (url === "/api/status") {
        body = { llm_mode: settings.llm_mode, cycle: null, goals: [], history: { status: "done", imported: 0, error: null, total: 0, finished_at: null } };
      } else if (url === "/api/setup/status") {
        return new Response(JSON.stringify({ code: "not_found", detail: "" }), { status: 404 });
      }
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const field = () => screen.findByLabelText<HTMLInputElement>(/^Modèle/);

test("mode Claude Code : le modèle par défaut est annoncé et modifiable", async () => {
  render(Setup, { garmin: "ok" });
  const input = await field();
  await waitFor(() => expect(input.placeholder).toBe("claude-sonnet-5-6"));
  expect(input.value).toBe("");
  await fireEvent.input(input, { target: { value: " claude-opus-5-6 " } });
  await fireEvent.click(screen.getByRole("button", { name: "Enregistrer le modèle" }));
  await waitFor(() => expect(saved).toEqual([{ llm_mode: "cli", anthropic_model: "claude-opus-5-6" }]));
});

test("vider le modèle revient au modèle par défaut", async () => {
  settings = { ...settings, anthropic_model: "claude-opus-5-6" };
  render(Setup, { garmin: "ok" });
  const input = await field();
  await waitFor(() => expect(input.value).toBe("claude-opus-5-6"));
  await fireEvent.input(input, { target: { value: "" } });
  await fireEvent.click(screen.getByRole("button", { name: "Enregistrer le modèle" }));
  await waitFor(() => expect(saved.at(-1)).toEqual({ llm_mode: "cli", anthropic_model: "" }));
});
