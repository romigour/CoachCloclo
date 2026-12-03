<script lang="ts">
  // Carte Leaflet des packs de cartes. Leaflet n'est chargé qu'ici, par import dynamique :
  // il reste hors du paquet principal (et du build mobile, qui n'a pas cette page).
  import { onDestroy, onMount } from "svelte";
  import type * as Leaflet from "leaflet";
  import type { LatLon, PackView } from "../../lib/api";

  let {
    packs,
    selected,
    pick = null,
    onpick,
    onselect,
  }: {
    packs: PackView[];
    selected: string | null;
    /** Carré du futur pack (formulaire de création), dessiné en orange pointillé. */
    pick?: { centre: LatLon; coteKm: number } | null;
    /** Clic sur la carte (placement du centre d'un nouveau pack). */
    onpick?: (p: LatLon) => void;
    /** Clic sur l'emprise d'un pack. */
    onselect?: (id: string) => void;
  } = $props();

  const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const ATTRIBUTION = "© contributeurs OpenStreetMap";
  const ORANGE = "#b9501f";

  let el = $state<HTMLDivElement>();
  let L = $state.raw<typeof Leaflet | null>(null);
  let map = $state.raw<Leaflet.Map | null>(null);
  let loadError = $state(false);
  let layers: Leaflet.LayerGroup | null = null;
  let destroyed = false;
  let framed: string | null = null; // ce sur quoi la vue a été cadrée
  let resizes: ResizeObserver | null = null;

  onMount(async () => {
    try {
      const [mod] = await Promise.all([import("leaflet"), import("leaflet/dist/leaflet.css")]);
      if (destroyed || !el) return;
      const lib = ((mod as unknown as { default?: typeof Leaflet }).default ?? mod) as typeof Leaflet;
      const m = lib.map(el, { zoomControl: true, doubleClickZoom: false });
      lib.tileLayer(TILES, { maxZoom: 19, attribution: ATTRIBUTION }).addTo(m);
      m.setView([46.6, 2.4], 6); // France entière
      m.on("click", (e: Leaflet.LeafletMouseEvent) => onpick?.({ lat: round(e.latlng.lat), lon: round(e.latlng.lng) }));
      layers = lib.layerGroup().addTo(m);
      if (typeof ResizeObserver !== "undefined") {
        resizes = new ResizeObserver(() => m.invalidateSize());
        resizes.observe(el);
      }
      L = lib;
      map = m;
    } catch {
      loadError = true;
    }
  });

  onDestroy(() => {
    destroyed = true;
    resizes?.disconnect();
    map?.remove();
  });

  const round = (x: number) => Math.round(x * 1e6) / 1e6;

  function accent(): string {
    return getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#1e5a4c";
  }

  /** Carré de `coteKm` de côté centré sur `c` (approximation sphérique, suffisante pour l'aperçu). */
  function square(c: LatLon, coteKm: number): [[number, number], [number, number]] {
    const dLat = coteKm / 2 / 111.32;
    const dLon = dLat / Math.max(Math.cos((c.lat * Math.PI) / 180), 0.01);
    return [[c.lat - dLat, c.lon - dLon], [c.lat + dLat, c.lon + dLon]];
  }

  $effect(() => {
    const lib = L;
    const m = map;
    if (!lib || !m || !layers) return;
    layers.clearLayers();
    const green = accent();
    let focus: Leaflet.LatLngBoundsExpression | null = null;
    let focusKey: string | null = null;
    const all: [number, number][] = [];

    for (const p of packs) {
      if (!p.bbox) continue; // pack ancien sans emprise connue
      const [s, w, n, e] = p.bbox;
      const bounds: [[number, number], [number, number]] = [[s, w], [n, e]];
      all.push([s, w], [n, e]);
      const available = p.status === "available";
      const on = p.id === selected;
      const color = available ? ORANGE : green;
      lib
        .rectangle(bounds, {
          color,
          weight: on ? 3.5 : 2,
          dashArray: available ? "8 6" : undefined,
          fillColor: color,
          fillOpacity: available ? (on ? 0.16 : 0.08) : on ? 0.28 : 0.16,
          bubblingMouseEvents: false,
        })
        .bindTooltip(p.nom, { direction: "center" })
        .on("click", () => onselect?.(p.id))
        .addTo(layers);
      if (on) {
        focus = bounds;
        focusKey = `pack:${p.id}`;
      }
    }

    if (pick) {
      const bounds = square(pick.centre, pick.coteKm);
      lib.rectangle(bounds, { color: ORANGE, weight: 2.5, dashArray: "9 6", fillColor: "#e8743b", fillOpacity: 0.12, interactive: false }).addTo(layers);
      lib
        .circleMarker([pick.centre.lat, pick.centre.lon], { radius: 8, color: "#ffffff", weight: 3, fillColor: "#e8743b", fillOpacity: 1, interactive: false })
        .addTo(layers);
      focus = bounds;
      focusKey = `pick:${pick.centre.lat},${pick.centre.lon},${pick.coteKm}`;
    }

    if (!focus && all.length) {
      focus = all;
      focusKey = `all:${packs.map((p) => p.id).join(",")}`;
    }
    if (focus && focusKey !== framed) {
      framed = focusKey;
      m.fitBounds(focus, { padding: [24, 24], maxZoom: 11 });
    }
  });
</script>

<div
  class="packs-map"
  bind:this={el}
  role="application"
  aria-label={onpick ? "Carte des packs : clique pour placer le centre du pack" : "Carte des packs"}
>
  {#if loadError}<p class="meta failed">Carte indisponible : recharge la page.</p>{/if}
</div>

<style>
  .packs-map { width: 100%; height: 100%; min-height: 280px; background: var(--sunken); }
  .failed { padding: 16px; }
</style>
