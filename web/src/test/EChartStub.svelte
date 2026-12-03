<script lang="ts">
  // Remplaçant d'EChart.svelte dans les tests (jsdom n'a pas de rendu SVG exploitable).
  // Un événement DOM « echartclick » (detail = paramètres ECharts) simule un clic sur le graphique,
  // « echartaxis » (detail = valeur ou null) un survol ; `pointer` est recopié dans data-pointer.
  type ClickParams = { name: string; dataIndex: number; seriesName?: string; data: unknown };
  let {
    option,
    label,
    onclick,
    onaxis,
    pointer = null,
  }: {
    option: unknown;
    label: string;
    height?: string;
    onclick?: (params: ClickParams) => void;
    onaxis?: (x: number | null) => void;
    pointer?: { seriesIndex: number; dataIndex: number } | null;
  } = $props();

  let el = $state<HTMLDivElement>();
  $effect(() => {
    if (!el) return;
    const fire = (e: Event) => onclick?.((e as CustomEvent<ClickParams>).detail);
    const axis = (e: Event) => onaxis?.((e as CustomEvent<number | null>).detail);
    el.addEventListener("echartclick", fire);
    el.addEventListener("echartaxis", axis);
    return () => {
      el?.removeEventListener("echartclick", fire);
      el?.removeEventListener("echartaxis", axis);
    };
  });
</script>

<div bind:this={el} role="img" aria-label={label} data-option={JSON.stringify(option)} data-pointer={JSON.stringify(pointer ?? null)}></div>
