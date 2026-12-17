<script lang="ts">
  // Remplaçant de RouteMap.svelte dans les tests (jsdom ne sait pas afficher Leaflet).
  // Un événement DOM « mapclick » (detail = {lat, lon, x, y}) simule un clic sur la carte,
  // « mapmove » un déplacement de la carte ;
  // « maphover » (detail = mètres le long du tracé ou null) simule le survol du tracé ;
  // les props sont recopiées en attributs data-* pour les vérifications.
  import type { LatLon, RouteProposal, WaysLayer } from "../lib/api";
  import type { ViaPoint } from "../lib/parcours";

  let {
    start,
    end,
    proposals,
    selected,
    zone = null,
    vias = [],
    sector = null,
    onpick,
    onmove,
    cursorM = null,
    onhover,
    ways = null,
  }: {
    start: LatLon | null;
    end: LatLon | null;
    proposals: RouteProposal[];
    selected: string | null;
    zone?: [[number, number], [number, number]] | null;
    vias?: ViaPoint[];
    sector?: { bearing: number; radiusKm: number } | null;
    onpick: (p: LatLon, at: { x: number; y: number }) => void;
    onmove?: () => void;
    onselect?: (id: string) => void;
    cursorM?: number | null;
    onhover?: (m: number | null) => void;
    ways?: WaysLayer | null;
  } = $props();

  let el = $state<HTMLDivElement>();
  $effect(() => {
    if (!el) return;
    const fire = (e: Event) => {
      const { lat, lon, x, y } = (e as CustomEvent<LatLon & { x: number; y: number }>).detail;
      onpick({ lat, lon }, { x, y });
    };
    const move = () => onmove?.();
    const hover = (e: Event) => onhover?.((e as CustomEvent<number | null>).detail);
    el.addEventListener("mapclick", fire);
    el.addEventListener("mapmove", move);
    el.addEventListener("maphover", hover);
    return () => {
      el?.removeEventListener("mapclick", fire);
      el?.removeEventListener("mapmove", move);
      el?.removeEventListener("maphover", hover);
    };
  });
</script>

<div
  bind:this={el}
  data-testid="route-map"
  role="application"
  aria-label="Carte du parcours"
  data-start={start ? JSON.stringify(start) : ""}
  data-end={end ? JSON.stringify(end) : ""}
  data-selected={selected ?? ""}
  data-zone={zone ? JSON.stringify(zone) : ""}
  data-vias={vias.length ? JSON.stringify(vias) : ""}
  data-sector={sector ? JSON.stringify(sector) : ""}
  data-cursor={cursorM == null ? "" : String(cursorM)}
  data-proposals={proposals.map((p) => p.id).join(",")}
  data-ways={ways ? String(ways.sections.length) : ""}
></div>
