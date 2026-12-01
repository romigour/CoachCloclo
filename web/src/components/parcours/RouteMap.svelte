<script lang="ts">
  // Carte Leaflet du générateur de parcours. Leaflet n'est chargé qu'ici, par import dynamique :
  // il reste hors du paquet principal (et du build mobile, qui n'a pas cette page).
  import { onDestroy, onMount } from "svelte";
  import type * as Leaflet from "leaflet";
  import type { LatLon, RouteProposal } from "../../lib/api";
  import { kmMarks, pointAt } from "../../lib/parcours";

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

  const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const ATTRIBUTION = "© contributeurs OpenStreetMap";
  const GREY = "#8a8f8b";

  let el = $state<HTMLDivElement>();
  let L = $state.raw<typeof Leaflet | null>(null);
  let map = $state.raw<Leaflet.Map | null>(null);
  let loadError = $state(false);
  let layers: Leaflet.LayerGroup | null = null;
  let destroyed = false;
  let fitted: string | null = null; // tracé sur lequel la vue a été cadrée

  onMount(async () => {
    try {
      const [mod] = await Promise.all([import("leaflet"), import("leaflet/dist/leaflet.css")]);
      if (destroyed || !el) return;
      const lib = ((mod as unknown as { default?: typeof Leaflet }).default ?? mod) as typeof Leaflet;
      // Pas de zoom au double-clic : ses deux clics déplaceraient le départ.
      const m = lib.map(el, { zoomControl: true, doubleClickZoom: false });
      lib.tileLayer(TILES, { maxZoom: 19, attribution: ATTRIBUTION }).addTo(m);
      if (start) m.setView([start.lat, start.lon], 14);
      else m.setView([46.6, 2.4], 6); // France entière
      m.on("click", (e: Leaflet.LeafletMouseEvent) => onpick({ lat: round(e.latlng.lat), lon: round(e.latlng.lng) }));
      layers = lib.layerGroup().addTo(m);
      L = lib;
      map = m;
    } catch {
      loadError = true;
    }
  });

  onDestroy(() => {
    destroyed = true;
    map?.remove();
  });

  const round = (x: number) => Math.round(x * 1e6) / 1e6;

  function accent(): string {
    return getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#1e5a4c";
  }

  // Redessine tracés et points à chaque changement.
  $effect(() => {
    const lib = L;
    const m = map;
    if (!lib || !m || !layers) return;
    layers.clearLayers();
    const color = accent();

    for (const p of proposals) {
      if (p.id === selected) continue;
      lib.polyline(p.geometry, { color: GREY, weight: 3, opacity: 0.7, interactive: false }).addTo(layers);
    }
    const chosen = proposals.find((p) => p.id === selected);
    if (chosen) {
      const line = lib.polyline(chosen.geometry, { color, weight: 5, opacity: 0.95, interactive: false }).addTo(layers);
      for (const mark of kmMarks(chosen.geometry)) {
        lib
          .marker([mark.lat, mark.lon], {
            icon: lib.divIcon({ className: "km-mark", html: `<span>${mark.km}</span>`, iconSize: [20, 20] }),
            keyboard: false,
            interactive: false,
          })
          .addTo(layers);
      }
      // Flèches de sens : à 500 m du départ et à mi-parcours.
      const total = chosen.distance_km * 1000;
      for (const at of [Math.min(500, total / 4), total / 2]) {
        const pt = pointAt(chosen.geometry, at);
        if (!pt) continue;
        lib
          .marker([pt.lat, pt.lon], {
            icon: lib.divIcon({
              className: "dir-arrow",
              html: `<span style="transform: rotate(${pt.heading - 90}deg); color: ${color}">➤</span>`,
              iconSize: [18, 18],
            }),
            keyboard: false,
            interactive: false,
          })
          .addTo(layers);
      }
      if (fitted !== chosen.id) {
        fitted = chosen.id;
        m.fitBounds(line.getBounds(), { padding: [24, 24] });
      }
    } else {
      fitted = null;
    }

    if (start) point(lib, start, color, "Départ");
    if (end) point(lib, end, "#e8743b", "Arrivée");
  });

  function point(lib: typeof Leaflet, p: LatLon, fill: string, label: string) {
    lib
      .circleMarker([p.lat, p.lon], {
        radius: 8, color: "#ffffff", weight: 2, fillColor: fill, fillOpacity: 1,
        bubblingMouseEvents: false, // un clic sur le point ne le déplace pas (l'infobulle reste au survol)
      })
      .bindTooltip(label, { direction: "top", offset: [0, -8] })
      .addTo(layers!);
  }

  // Départ placé hors de la vue (recherche, « Ma position ») : la carte s'y déplace.
  $effect(() => {
    const m = map;
    if (!m || !start || selected) return;
    const at: [number, number] = [start.lat, start.lon];
    if (!m.getBounds().contains(at)) m.setView(at, Math.max(m.getZoom(), 13));
  });
</script>

<div class="route-map" bind:this={el} role="application" aria-label="Carte du parcours : clique pour placer le départ ou l'arrivée">
  {#if loadError}<p class="meta failed">Carte indisponible : recharge la page.</p>{/if}
</div>

<style>
  .route-map { width: 100%; height: 100%; min-height: 300px; background: var(--sunken); }
  .failed { padding: 16px; }
  .route-map :global(.km-mark span) {
    display: grid; place-items: center; width: 20px; height: 20px; border-radius: 50%;
    background: #ffffff; color: #1a1c1b; border: 2px solid var(--accent); font: 700 10px/1 var(--font-text);
  }
  .route-map :global(.dir-arrow span) {
    display: grid; place-items: center; width: 18px; height: 18px; font-size: 16px; line-height: 1;
    text-shadow: 0 0 2px #ffffff, 0 0 2px #ffffff;
  }
  .route-map :global(.km-mark), .route-map :global(.dir-arrow) { background: none; border: 0; }
</style>
