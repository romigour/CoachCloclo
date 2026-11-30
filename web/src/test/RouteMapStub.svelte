<script lang="ts">
  // Remplaçant de RouteMap.svelte dans les tests (jsdom ne sait pas afficher Leaflet).
  // Un événement DOM « mapclick » (detail = {lat, lon}) simule un clic sur la carte ;
  // les props sont recopiées en attributs data-* pour les vérifications.
  import type { LatLon, RouteProposal } from "../lib/api";

  let {
    start,
    end,
    proposals,
    selected,
    onpick,
  }: {
    start: LatLon | null;
    end: LatLon | null;
    proposals: RouteProposal[];
    selected: string | null;
    onpick: (p: LatLon) => void;
  } = $props();

  let el = $state<HTMLDivElement>();
  $effect(() => {
    if (!el) return;
    const fire = (e: Event) => onpick((e as CustomEvent<LatLon>).detail);
    el.addEventListener("mapclick", fire);
    return () => el?.removeEventListener("mapclick", fire);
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
  data-proposals={proposals.map((p) => p.id).join(",")}
></div>
