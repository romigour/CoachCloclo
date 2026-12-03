<script lang="ts">
  // Remplaçant de PacksMap.svelte dans les tests (jsdom ne sait pas afficher Leaflet).
  // Un événement DOM « mapclick » (detail = {lat, lon}) simule un clic sur la carte ;
  // les props sont recopiées en attributs data-* pour les vérifications.
  import type { LatLon, PackView } from "../lib/api";

  let {
    packs,
    selected,
    pick = null,
    onpick,
  }: {
    packs: PackView[];
    selected: string | null;
    pick?: { centre: LatLon; coteKm: number } | null;
    onpick?: (p: LatLon) => void;
    onselect?: (id: string) => void;
  } = $props();

  let el = $state<HTMLDivElement>();
  $effect(() => {
    if (!el) return;
    const fire = (e: Event) => onpick?.((e as CustomEvent<LatLon>).detail);
    el.addEventListener("mapclick", fire);
    return () => el?.removeEventListener("mapclick", fire);
  });
</script>

<div
  bind:this={el}
  data-testid="packs-map"
  role="application"
  aria-label="Carte des packs"
  data-packs={packs.map((p) => p.id).join(",")}
  data-selected={selected ?? ""}
  data-pick={pick ? JSON.stringify(pick) : ""}
></div>
