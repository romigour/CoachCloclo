<script lang="ts">
  import EChart from "./EChart.svelte";
  import { addDays, type Period } from "../../lib/stats/filter";
  import { themeColors } from "../../lib/stats/echarts";
  import { fmtDay, fmtMonth, fmtMonthShort, fmtNumber } from "../../lib/stats/format";
  import { tooltipTheme } from "../../lib/stats/color";
  import { GROUP_LABEL, GROUP_VAR, type groupSeries } from "../../lib/stats/sports";

  /** Barres empilées par groupe de sport (Autres sports, Calories). */
  let {
    data,
    unit,
    decimals = 0,
    label,
    onpick,
  }: {
    data: ReturnType<typeof groupSeries>;
    unit: string;
    decimals?: number;
    /** Début du nom accessible, complété par « par semaine » ou « par mois ». */
    label: string;
    onpick: (period: Period) => void;
  } = $props();

  const per = $derived(data.bucket === "week" ? "semaine" : "mois");
  const round = (v: number) => Math.round(v * 10 ** decimals) / 10 ** decimals;
  const axisLabel = (l: string) => (data.bucket === "week" ? fmtDay(l, false) : fmtMonthShort(l));
  const title = (l: string) => (data.bucket === "week" ? `Semaine du ${fmtDay(l)}` : fmtMonth(l));

  const option = $derived.by(() => {
    const c = themeColors();
    const fmt = (v: number) => `${fmtNumber(v, decimals)} ${unit}`;
    return {
      grid: { top: 16, left: 4, right: 8, bottom: 4, containLabel: true },
      tooltip: {
        ...tooltipTheme(c),
        trigger: "axis",
        axisPointer: { type: "shadow" },
        formatter: (items: { dataIndex: number; seriesName: string; value: number | null; marker: string }[]) => {
          const i = items[0]?.dataIndex ?? 0;
          const total = data.series.reduce((s, x) => s + x.values[i], 0);
          const rows = items
            .filter((it) => it.value != null && it.value > 0)
            .map((it) => `${it.marker}${it.seriesName} : <b>${fmt(it.value as number)}</b>`);
          return [`<b>${title(data.labels[i])}</b>`, ...rows, `Total : <b>${fmt(total)}</b>`].join("<br/>");
        },
      },
      xAxis: {
        type: "category",
        data: data.labels,
        axisLabel: { color: c.muted, formatter: axisLabel, hideOverlap: true },
        axisLine: { lineStyle: { color: c.border } },
        axisTick: { show: false },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: c.muted, formatter: (v: number) => `${fmtNumber(v)} ${unit}` },
        splitLine: { lineStyle: { color: c.border, type: "dashed" } },
      },
      series: data.series.map((s) => ({
        type: "bar",
        stack: "total",
        name: GROUP_LABEL[s.group],
        data: s.values.map(round),
        itemStyle: { color: c.groups[s.group], borderColor: c.surface, borderWidth: 1 },
        barMaxWidth: 28,
        emphasis: { focus: "series" },
      })),
    };
  });

  /** Clic sur une barre : la semaine (lundi-dimanche) ou le mois correspondant. */
  function click(p: { dataIndex: number }) {
    const l = data.labels[p.dataIndex];
    if (!l) return;
    if (data.bucket === "week") return onpick({ from: l, to: addDays(l, 6) });
    const [y, m] = l.split("-").map(Number);
    const next = m === 12 ? `${y + 1}-01-01` : `${y}-${String(m + 1).padStart(2, "0")}-01`;
    onpick({ from: `${l}-01`, to: addDays(next, -1) });
  }
</script>

{#if data.series.length === 0}
  <p class="empty">Pas assez de données sur cette période</p>
{:else}
  <EChart {option} height="280px" onclick={click} label="{label} par {per} et par sport" />
  <ul class="legend">
    {#each data.series as s (s.group)}
      <li><span class="swatch" style:background="var({GROUP_VAR[s.group]})"></span>{GROUP_LABEL[s.group]}</li>
    {/each}
  </ul>
  <p class="hint">Un clic sur une barre limite la période à {data.bucket === "week" ? "cette semaine" : "ce mois"}.</p>
{/if}

<style>
  .legend {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 14px;
    list-style: none;
    padding: 0;
    margin: 0;
    font-size: 12px;
    color: var(--text-2);
  }
  .legend li { display: inline-flex; align-items: center; gap: 6px; }
  .swatch { width: 10px; height: 10px; border-radius: 3px; display: inline-block; }
  .hint { color: var(--muted); font-size: 12px; }
</style>
