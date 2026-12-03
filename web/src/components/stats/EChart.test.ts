import { fireEvent, render, screen } from "@testing-library/svelte";
import { vi, it, expect, beforeEach } from "vitest";

const handlers: Record<string, (e: unknown) => void> = {};
const chart = {
  setOption: vi.fn(),
  on: vi.fn((name: string, fn: (e: unknown) => void) => {
    handlers[name] = fn;
  }),
  resize: vi.fn(),
  dispose: vi.fn(),
  dispatchAction: vi.fn(),
};
const init = vi.fn(() => chart);
vi.mock("../../lib/stats/echarts", () => ({ echarts: { init: (...a: unknown[]) => (init as any)(...a) } }));

import EChart from "./EChart.svelte";

beforeEach(() => {
  vi.clearAllMocks();
  for (const k of Object.keys(handlers)) delete handlers[k];
});

it("un changement d'option rappelle setOption sans ré-init ni dispose", async () => {
  const { rerender, unmount } = render(EChart, { option: { a: 1 }, label: "L" });
  expect(init).toHaveBeenCalledTimes(1);
  expect(chart.setOption).toHaveBeenLastCalledWith({ a: 1 }, true);
  await rerender({ option: { a: 2 }, label: "L" });
  expect(chart.setOption).toHaveBeenCalledTimes(2);
  expect(chart.setOption).toHaveBeenLastCalledWith({ a: 2 }, true);
  expect(init).toHaveBeenCalledTimes(1);
  expect(chart.dispose).not.toHaveBeenCalled();
  unmount();
  expect(chart.dispose).toHaveBeenCalledTimes(1);
});

it("onaxis reçoit la valeur de l'axe au survol, puis null à la sortie", () => {
  const onaxis = vi.fn();
  render(EChart, { option: {}, label: "L", onaxis });
  fireEvent.mouseEnter(screen.getByRole("img"));
  handlers.updateAxisPointer({ axesInfo: [{ value: 3.25 }] });
  handlers.globalout({});
  expect(onaxis.mock.calls).toEqual([[3.25], [null]]);
});

it("pointer pilote showTip puis hideTip", async () => {
  const { rerender } = render(EChart, { option: {}, label: "L", pointer: null });
  expect(chart.dispatchAction).not.toHaveBeenCalled();
  await rerender({ option: {}, label: "L", pointer: { seriesIndex: 0, dataIndex: 4 } });
  expect(chart.dispatchAction).toHaveBeenLastCalledWith({ type: "showTip", seriesIndex: 0, dataIndex: 4 });
  await rerender({ option: {}, label: "L", pointer: null });
  expect(chart.dispatchAction).toHaveBeenLastCalledWith({ type: "hideTip" });
});

it("onaxis ignore le curseur piloté par pointer (souris hors du graphique)", () => {
  const onaxis = vi.fn();
  render(EChart, { option: {}, label: "L", onaxis });
  handlers.updateAxisPointer({ axesInfo: [{ value: 3.25 }] });
  expect(onaxis).not.toHaveBeenCalled();
});

it("onaxis reçoit null quand la souris passe hors de la zone tracée (étiquettes d'axes)", () => {
  const onaxis = vi.fn();
  render(EChart, { option: {}, label: "L", onaxis });
  fireEvent.mouseEnter(screen.getByRole("img"));
  handlers.updateAxisPointer({ axesInfo: [{ value: 3.25 }] });
  handlers.updateAxisPointer({ axesInfo: [] });
  handlers.updateAxisPointer({ axesInfo: [] });
  expect(onaxis.mock.calls).toEqual([[3.25], [null]]);
});
