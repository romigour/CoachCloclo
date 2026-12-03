<script lang="ts">
  import { onMount } from "svelte";
  import type { EChartsCoreOption, ECharts } from "echarts/core";
  import { echarts } from "../../lib/stats/echarts";

  type ClickParams = { name: string; dataIndex: number; seriesName?: string; data: unknown };

  let {
    option,
    height = "280px",
    onclick,
    label,
    onaxis,
    pointer = null,
  }: {
    option: EChartsCoreOption;
    height?: string;
    onclick?: (params: ClickParams) => void;
    label: string;
    /** Valeur de l'axe sous la souris (null quand elle quitte le graphique). */
    onaxis?: (x: number | null) => void;
    /** Point dont l'infobulle et le curseur sont affichés depuis l'extérieur (null : rien). */
    pointer?: { seriesIndex: number; dataIndex: number } | null;
  } = $props();

  let el: HTMLDivElement;
  let chart: ECharts | null = null;
  // Souris sur le graphique : seul ce survol est remonté par onaxis. Le curseur piloté par
  // `pointer` déclenche aussi updateAxisPointer, qu'il ne faut pas renvoyer à l'appelant.
  let inside = false;
  let axisShown: number | null = null;

  // Init unique au montage ; le thème est porté par l'option (recalculée par le parent
  // via themeColors(), réactif), donc pas de ré-init.
  onMount(() => {
    // Police de l'app pour tous les textes du graphique (axes, légendes, infobulles).
    const font = getComputedStyle(document.documentElement).getPropertyValue("--font-text").trim();
    chart = echarts.init(el, font ? { textStyle: { fontFamily: font } } : undefined, { renderer: "svg" });
    chart.on("click", (p: unknown) => onclick?.(p as ClickParams));
    chart.on("updateAxisPointer", (e: unknown) => {
      const value = (e as { axesInfo?: { value?: unknown }[] }).axesInfo?.[0]?.value;
      if (!inside) return;
      if (typeof value === "number") onaxis?.((axisShown = value));
      // hors de la zone tracée (étiquettes d'axes) : plus de valeur, le curseur disparaît
      else if (axisShown !== null) onaxis?.((axisShown = null));
    });
    chart.on("globalout", () => onaxis?.((axisShown = null)));
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => chart?.resize()) : null;
    ro?.observe(el);
    return () => {
      ro?.disconnect();
      chart?.dispose();
      chart = null;
    };
  });

  $effect(() => {
    const o = option;
    chart?.setOption(o, true);
  });

  // Après setOption (déclaré après) : showTip s'applique à l'option courante.
  let shown = false;
  $effect(() => {
    const p = pointer;
    if (!chart) return;
    if (p) {
      chart.dispatchAction({ type: "showTip", seriesIndex: p.seriesIndex, dataIndex: p.dataIndex });
      shown = true;
    } else if (shown) {
      chart.dispatchAction({ type: "hideTip" });
      shown = false;
    }
  });

  function leave() {
    inside = false;
    axisShown = null;
    onaxis?.(null);
  }
</script>

<div bind:this={el} onmouseenter={() => (inside = true)} onmouseleave={leave} role="img" aria-label={label} style:height style:width="100%"></div>
