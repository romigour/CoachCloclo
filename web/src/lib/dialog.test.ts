import { fireEvent } from "@testing-library/svelte";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { dialog } from "./dialog";

let opener: HTMLButtonElement;
let node: HTMLElement;

beforeEach(() => {
  document.body.innerHTML = `
    <button id="opener">Ouvrir</button>
    <div id="dialog"><input id="first" /><button disabled>Bloqué</button><button id="last">Annuler</button></div>`;
  opener = document.querySelector("#opener")!;
  node = document.querySelector("#dialog")!;
  opener.focus();
});
afterEach(() => (document.body.innerHTML = ""));

const active = () => document.activeElement?.id;
/** Vrai si le navigateur garde la main sur la touche (aucun `preventDefault`). */
const press = (key: string, init = {}) => fireEvent.keyDown(document.activeElement ?? document.body, { key, ...init });

test("le focus entre dans la fenêtre puis revient au bouton qui l'a ouverte", () => {
  const action = dialog(node, {});
  expect(active()).toBe("dialog");
  action.destroy();
  expect(active()).toBe("opener");
});

test("fermeture après disparition du bouton : pas d'erreur", () => {
  const action = dialog(node, {});
  opener.remove();
  expect(() => action.destroy()).not.toThrow();
});

test("Échap ferme, sauf pendant un envoi, et plus du tout une fois la fenêtre détruite", async () => {
  const onclose = vi.fn();
  const action = dialog(node, { onclose, busy: true });
  await press("Escape");
  expect(onclose).not.toHaveBeenCalled();
  action.update({ onclose, busy: false });
  (document.activeElement as HTMLElement).blur(); // un bouton désactivé pendant l'envoi perd le focus
  await press("Escape");
  expect(onclose).toHaveBeenCalledTimes(1);
  action.destroy();
  await press("Escape");
  expect(onclose).toHaveBeenCalledTimes(1);
});

test("Tab tourne dans la fenêtre, sans s'arrêter sur un bouton désactivé", async () => {
  const action = dialog(node, {});
  document.querySelector<HTMLElement>("#last")!.focus();
  expect(await press("Tab")).toBe(false);
  expect(active()).toBe("first");
  expect(await press("Tab", { shiftKey: true })).toBe(false);
  expect(active()).toBe("last");
  // au milieu, le navigateur fait son travail
  document.querySelector<HTMLElement>("#first")!.focus();
  expect(await press("Tab")).toBe(true);
  // focus perdu sur la page : on revient dans la fenêtre
  opener.focus();
  await press("Tab");
  expect(active()).toBe("first");
  action.destroy();
});
