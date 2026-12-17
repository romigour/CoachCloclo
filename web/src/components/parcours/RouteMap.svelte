<script lang="ts">
  // Carte Leaflet du générateur de parcours. Leaflet n'est chargé qu'ici, par import dynamique :
  // il reste hors du paquet principal (et du build mobile, qui n'a pas cette page).
  import { onDestroy, onMount } from "svelte";
  import type * as Leaflet from "leaflet";
  import type { LatLon, RouteProposal, WaysLayer } from "../../lib/api";
  import { gradeColor } from "../../lib/climbs";
  import {
    alongM, groupPaths, kmMarks, nearestOnLine, pathWeight, pointAt, poiMarkers, ROUTE_COLOR, sectorOutline,
    type ImposedClimb, type SectorView, type ViaPoint,
  } from "../../lib/parcours";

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
    onselect,
    cursorM = null,
    onhover,
    ways = null,
    climbs = [],
    climb = null,
    circle = null,
    imposed = null,
    onclimb,
    oncircle,
  }: {
    start: LatLon | null;
    end: LatLon | null;
    proposals: RouteProposal[];
    selected: string | null;
    /** Emprise explorée pour la boucle demandée, dessinée en pointillé tant qu'il n'y a ni tracé ni côté choisi. */
    zone?: [[number, number], [number, number]] | null;
    /** Points de passage, numérotés dans l'ordre de saisie. */
    vias?: ViaPoint[];
    /** Côté choisi pour la boucle, dessiné en pointillé tant qu'il n'y a pas de tracé. */
    sector?: SectorView | null;
    /** Clic sur la carte : l'endroit, et sa position en pixels dans la carte. */
    onpick: (p: LatLon, at: { x: number; y: number }) => void;
    /** La carte bouge (glissée, zoomée, redimensionnée). */
    onmove?: () => void;
    /** Clic sur le numéro d'une proposition. */
    onselect?: (id: string) => void;
    /** Point survolé sur le profil : distance (m) le long du tracé choisi. */
    cursorM?: number | null;
    /** Survol du tracé choisi (à 15 px au plus) : distance (m) le long du tracé, null en dehors. */
    onhover?: (m: number | null) => void;
    /** Couche des chemins du générateur, ou null pour ne pas l'afficher. */
    ways?: WaysLayer | null;
    /** Côtes trouvées, colorées selon leur pente. */
    climbs?: { id: string; name: string; grade: number; geometry: [number, number][] }[];
    /** Côte choisie, ramenée dans la vue si elle n'y est pas. */
    climb?: string | null;
    /** Zone de recherche des côtes ; `frame` change quand la vue doit s'y cadrer. */
    circle?: { center: LatLon; radiusKm: number; frame?: string | null } | null;
    /** Côte que les boucles demandées doivent monter. */
    imposed?: ImposedClimb | null;
    onclimb?: (id: string) => void;
    /** Repère du centre lâché ailleurs ; absent : il ne se déplace pas. */
    oncircle?: (center: LatLon) => void;
  } = $props();

  const HOVER_PX = 15;
  /** Distance (px) à laquelle un clic compte encore pour une côte. */
  const CLIMB_CLICK_PX = 8;

  const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const ATTRIBUTION = "© contributeurs OpenStreetMap";
  const GREY = "#6f7571";
  const END = "#1a1c1b";
  /** Viseur : le départ reste visible au milieu quand il est aussi le centre. */
  const CENTER_PIN =
    '<svg viewBox="0 0 40 40" width="40" height="40" fill="none" stroke-linecap="round"><g stroke="#ffffff" stroke-width="7"><circle cx="20" cy="20" r="13"/><path d="M20 2v6M20 32v6M2 20h6M32 20h6"/></g><g stroke="currentColor" stroke-width="3.5"><circle cx="20" cy="20" r="13"/><path d="M20 2v6M20 32v6M2 20h6M32 20h6"/></g></svg>';

  let el = $state<HTMLDivElement>();
  let L = $state.raw<typeof Leaflet | null>(null);
  let map = $state.raw<Leaflet.Map | null>(null);
  let loadError = $state(false);
  let layers: Leaflet.LayerGroup | null = null;
  // Couche à part pour le point survolé : il bouge sans redessiner les tracés.
  let cursorLayer = $state.raw<Leaflet.LayerGroup | null>(null);
  // Points d'intérêt de la proposition choisie : redessinés quand elle change.
  let poiLayer = $state.raw<Leaflet.LayerGroup | null>(null);
  // Côtes : pane sous les tracés, rendu canvas (des centaines de traits cliquables).
  let climbsLayer = $state.raw<Leaflet.LayerGroup | null>(null);
  let climbsRenderer: Leaflet.Canvas | null = null;
  let chosenClimbLayer = $state.raw<Leaflet.LayerGroup | null>(null);
  let circleLayer = $state.raw<Leaflet.LayerGroup | null>(null);
  let circleSeen: { radiusKm: number; frame: string | null } | null = null; // zone déjà cadrée
  // Tracé choisi, lu par le survol (hors réactivité) ; dernière valeur émise, pour ne pas répéter null.
  let hoverGeometry: [number, number][] | null = null;
  let lastHover: number | null = null;
  let destroyed = false;
  let fitted: string | null = null; // tracé sur lequel la vue a été cadrée
  let chosenBounds: Leaflet.LatLngBounds | null = null;
  let resizes: ResizeObserver | null = null;
  // Chemins du générateur : pane dédié sous les tracés, rendu canvas (des milliers de tronçons).
  let pathsLayer = $state.raw<Leaflet.LayerGroup | null>(null);
  let pathsRenderer: Leaflet.Canvas | null = null;
  let pathLines: { line: Leaflet.Polyline; extra: number }[] = [];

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
      m.on("click", (e: Leaflet.LeafletMouseEvent) =>
        onpick({ lat: round(e.latlng.lat), lon: round(e.latlng.lng) }, { x: e.containerPoint.x, y: e.containerPoint.y }));
      m.on("movestart zoomstart", () => onmove?.());
      // Pane des chemins entre le fond (200) et les tracés (400), transparent aux clics.
      const pane = m.createPane("paths");
      pane.style.zIndex = "300";
      pane.style.pointerEvents = "none";
      pathsRenderer = lib.canvas({ pane: "paths" });
      pathsLayer = lib.layerGroup().addTo(m);
      m.on("zoomend", () => {
        const w = pathWeight(m.getZoom());
        for (const { line, extra } of pathLines) line.setStyle({ weight: w + extra });
      });
      m.createPane("climbs").style.zIndex = "350";
      climbsRenderer = lib.canvas({ pane: "climbs", tolerance: CLIMB_CLICK_PX });
      climbsLayer = lib.layerGroup().addTo(m);
      circleLayer = lib.layerGroup().addTo(m);
      chosenClimbLayer = lib.layerGroup().addTo(m);
      layers = lib.layerGroup().addTo(m);
      poiLayer = lib.layerGroup().addTo(m);
      cursorLayer = lib.layerGroup().addTo(m);
      m.on("mousemove", (e: Leaflet.LeafletMouseEvent) => {
        const near = hoverGeometry
          ? nearestOnLine(
              hoverGeometry.map(([lat, lon]) => {
                const pt = m.latLngToContainerPoint([lat, lon]);
                return [pt.x, pt.y] as [number, number];
              }),
              [e.containerPoint.x, e.containerPoint.y],
            )
          : null;
        emitHover(near && hoverGeometry && near.dist <= HOVER_PX ? alongM(hoverGeometry, near.seg, near.t) : null);
      });
      m.on("mouseout", () => emitHover(null));
      // La carte change de taille (bandeau de détail, rotation, fenêtre) : Leaflet doit le savoir,
      // et le tracé choisi est recadré.
      if (typeof ResizeObserver !== "undefined") {
        resizes = new ResizeObserver(() => {
          m.invalidateSize();
          if (chosenBounds) m.fitBounds(chosenBounds, { padding: [32, 32] });
          else showClimb();
        });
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

  function emitHover(at: number | null) {
    if (at === null && lastHover === null) return;
    lastHover = at;
    onhover?.(at);
  }

  const round = (x: number) => Math.round(x * 1e6) / 1e6;

  function accent(): string {
    return getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#1e5a4c";
  }

  /** Tracé dont on montre le profil : proposition ou côte choisie. */
  const chosenClimb = $derived(climbs.find((c) => c.id === climb) ?? null);
  const traced = $derived(proposals.find((p) => p.id === selected)?.geometry ?? chosenClimb?.geometry ?? null);
  $effect(() => {
    hoverGeometry = traced && traced.length > 1 ? traced : null;
  });

  // Redessine tracés et points à chaque changement.
  $effect(() => {
    const lib = L;
    const m = map;
    if (!lib || !m || !layers) return;
    layers.clearLayers();
    const green = accent();

    if (zone && !sector && !proposals.length) {
      lib.rectangle(zone, { color: green, weight: 2, dashArray: "6 6", fillColor: green, fillOpacity: 0.06, interactive: false }).addTo(layers);
    }
    if (sector && start && !proposals.length) {
      lib.polygon(sectorOutline(start, sector), { color: green, weight: 2, dashArray: "3 6", fillColor: green, fillOpacity: 0.12, interactive: false }).addTo(layers);
    }

    if (imposed) {
      // halo large : la côte se voit encore sous le tracé choisi
      const color = gradeColor(imposed.grade);
      lib.polyline(imposed.geometry, { color, weight: 21, opacity: 0.55, interactive: false }).addTo(layers);
      lib
        .polyline(imposed.geometry, { color, weight: 5, opacity: 1 })
        .bindTooltip(text(`Côte : ${imposed.name}`), { sticky: true, direction: "top", offset: [0, -8] })
        .addTo(layers);
    }

    for (const p of proposals) {
      if (p.id === selected) continue;
      lib.polyline(p.geometry, { color: GREY, weight: 3.5, opacity: 0.75, interactive: false }).addTo(layers);
    }
    const chosen = proposals.find((p) => p.id === selected);
    if (chosen) {
      // liseré blanc sous le tracé : il se détache aussi sur les zones sombres (forêt, eau)
      lib.polyline(chosen.geometry, { color: "#ffffff", weight: 9, opacity: 0.95, interactive: false }).addTo(layers);
      const line = lib.polyline(chosen.geometry, { color: ROUTE_COLOR, weight: 5, opacity: 1, interactive: false }).addTo(layers);
      for (const mark of kmMarks(chosen.geometry)) {
        lib
          .marker([mark.lat, mark.lon], {
            icon: lib.divIcon({ className: "km-mark", html: `<span>${mark.km}</span>`, iconSize: [18, 18] }),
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
              html: `<svg viewBox="0 0 24 24" width="18" height="18" style="transform: rotate(${pt.heading}deg)"><path d="M12 3l7 17-7-4-7 4z" fill="${ROUTE_COLOR}" stroke="#ffffff" stroke-width="2" stroke-linejoin="round"/></svg>`,
              iconSize: [18, 18],
            }),
            keyboard: false,
            interactive: false,
          })
          .addTo(layers);
      }
      chosenBounds = line.getBounds();
      if (fitted !== chosen.id) {
        fitted = chosen.id;
        m.fitBounds(line.getBounds(), { padding: [32, 32] });
      }
    } else {
      fitted = null;
      chosenBounds = null;
    }

    // Numéros des propositions, à mi-parcours : ils renvoient aux fiches et se cliquent.
    proposals.forEach((p, i) => {
      const pt = pointAt(p.geometry, (p.distance_km * 1000) / 2);
      if (!pt) return;
      lib
        .marker([pt.lat, pt.lon], {
          icon: lib.divIcon({
            className: `route-pin${p.id === selected ? " on" : ""}`,
            html: `<span>${i + 1}</span>`,
            iconSize: [28, 28],
          }),
          title: `Proposition ${i + 1}`,
          zIndexOffset: p.id === selected ? 1000 : 0,
          bubblingMouseEvents: false,
        })
        .on("click", () => onselect?.(p.id))
        .addTo(layers!);
    });

    vias.forEach((p, i) => {
      const name = p.name ? `Point ${i + 1} · ${p.name}` : `Point ${i + 1}`;
      lib
        .marker([p.lat, p.lon], {
          icon: lib.divIcon({ className: "via-pin", html: `<span>${i + 1}</span>`, iconSize: [26, 26] }),
          alt: name,
          keyboard: false,
          zIndexOffset: 500,
          bubblingMouseEvents: false, // un clic sur le repère n'ouvre pas le menu
        })
        .bindTooltip(text(name), { direction: "top", offset: [0, -12] })
        .addTo(layers!);
    });

    if (start) point(lib, start, green, "Départ");
    if (end) point(lib, end, END, "Arrivée");
  });

  /** Infobulle en texte brut : Leaflet lit une chaîne comme du HTML, et ces noms viennent de l'extérieur. */
  function text(content: string): HTMLElement {
    const span = document.createElement("span");
    span.textContent = content;
    return span;
  }

  function point(lib: typeof Leaflet, p: LatLon, fill: string, label: string) {
    lib
      .circleMarker([p.lat, p.lon], {
        radius: 9, color: "#ffffff", weight: 3, fillColor: fill, fillOpacity: 1,
        bubblingMouseEvents: false, // un clic sur le point ne le déplace pas (l'infobulle reste au survol)
      })
      .bindTooltip(label, { direction: "top", offset: [0, -8] })
      .addTo(layers!);
  }

  // Chemins du générateur, colorés par classe ; liseré vert dessous pour la forêt.
  // Une ligne multiple par style : quelques objets Leaflet au lieu de dizaines de milliers.
  $effect(() => {
    const lib = L;
    const m = map;
    const group = pathsLayer;
    const layer = ways;
    if (!lib || !m || !group || !pathsRenderer) return;
    group.clearLayers();
    pathLines = [];
    if (!layer) return;
    const w = pathWeight(m.getZoom());
    for (const g of groupPaths(layer.sections)) {
      const extra = g.forest ? 3 : 0;
      const line = lib
        .polyline(g.lines, { renderer: pathsRenderer, pane: "paths", color: g.color, weight: w + extra, opacity: 0.95, dashArray: g.dash, interactive: false })
        .addTo(group);
      pathLines.push({ line, extra });
    }
  });

  // Points d'intérêt de la proposition choisie : ronds, l'objectif plus grand ; infobulle = nom, libellé, km.
  $effect(() => {
    const lib = L;
    const group = poiLayer;
    if (!lib || !group) return;
    group.clearLayers();
    for (const mk of poiMarkers(proposals.find((p) => p.id === selected))) {
      lib
        .circleMarker([mk.lat, mk.lon], {
          radius: mk.objective ? 10 : 6, color: "#ffffff", weight: 3, fillColor: ROUTE_COLOR, fillOpacity: 1,
          bubblingMouseEvents: false,
        })
        .bindTooltip(text(mk.title), { direction: "top", offset: [0, -8] })
        .addTo(group);
    }
  });

  // Point survolé sur le profil, sur le tracé choisi (au-delà de la fin : dernier point).
  $effect(() => {
    const lib = L;
    const group = cursorLayer;
    if (!lib || !group) return;
    group.clearLayers();
    if (cursorM == null || !traced?.length) return;
    const pt = pointAt(traced, cursorM);
    const last = traced[traced.length - 1];
    lib
      .circleMarker(pt ? [pt.lat, pt.lon] : last, {
        radius: 7, color: "#ffffff", weight: 3, fillColor: ROUTE_COLOR, fillOpacity: 1, interactive: false,
      })
      .addTo(group);
  });

  // Départ placé hors de la vue (recherche, « Ma position ») : la carte s'y déplace.
  $effect(() => {
    const m = map;
    if (!m || !start || selected || circle) return;
    const at: [number, number] = [start.lat, start.lon];
    // hors de la vue, ou placé sur une vue trop large (France entière) : on rapproche
    if (!m.getBounds().contains(at) || m.getZoom() < 11) m.setView(at, Math.max(m.getZoom(), 13));
  });

  // Côtes trouvées. Le canvas ne reçoit les clics que s'il y a des côtes.
  $effect(() => {
    const lib = L;
    const pane = map?.getPane("climbs");
    if (!lib || !pane || !climbsLayer || !climbsRenderer) return;
    climbsLayer.clearLayers();
    pane.style.pointerEvents = climbs.length ? "" : "none";
    for (const c of climbs) {
      lib
        .polyline(c.geometry, {
          renderer: climbsRenderer, pane: "climbs", color: gradeColor(c.grade), weight: 4, opacity: 0.95,
          bubblingMouseEvents: false, // choisir une côte n'ouvre pas le menu
        })
        .bindTooltip(text(c.name), { sticky: true, direction: "top", offset: [0, -8] })
        .on("click", () => onclimb?.(c.id))
        .addTo(climbsLayer);
    }
  });

  // Côte choisie : même couleur, plus épaisse, sur un liseré blanc.
  $effect(() => {
    const lib = L;
    const group = chosenClimbLayer;
    if (!lib || !group) return;
    group.clearLayers();
    if (!chosenClimb) return;
    const { geometry, grade } = chosenClimb;
    lib.polyline(geometry, { color: "#ffffff", weight: 11, opacity: 0.95, interactive: false }).addTo(group);
    lib.polyline(geometry, { color: gradeColor(grade), weight: 7, opacity: 1, interactive: false }).addTo(group);
  });
  $effect(() => {
    if (map && chosenClimb) showClimb();
  });
  /** Ramène la côte choisie dans la vue ; rien à faire si on la voit déjà en entier. */
  function showClimb() {
    if (!map || !chosenClimb) return;
    if (chosenClimb.geometry.every((p) => map!.getBounds().contains(p))) return;
    map.fitBounds(chosenClimb.geometry, { padding: [48, 48], maxZoom: 15 });
  }

  // Zone de recherche des côtes : cercle, et repère du centre à glisser.
  $effect(() => {
    const lib = L;
    const group = circleLayer;
    if (!lib || !group) return;
    group.clearLayers();
    if (!circle) return;
    const at: [number, number] = [circle.center.lat, circle.center.lon];
    const green = accent();
    const ring = lib
      .circle(at, { radius: circle.radiusKm * 1000, color: green, weight: 2, dashArray: "6 6", fillColor: green, fillOpacity: 0.05, interactive: false })
      .addTo(group);
    const moved = oncircle;
    lib
      .marker(at, {
        icon: lib.divIcon({ className: "center-pin", html: CENTER_PIN, iconSize: [40, 40] }),
        draggable: !!moved,
        keyboard: false,
        alt: "Centre de la recherche",
        zIndexOffset: 800,
      })
      .on("drag", (e) => ring.setLatLng((e.target as Leaflet.Marker).getLatLng()))
      .on("dragend", (e) => {
        const p = (e.target as Leaflet.Marker).getLatLng();
        moved?.({ lat: round(p.lat), lon: round(p.lng) });
      })
      .addTo(group);
  });

  // La vue se cadre sur la zone quand elle apparaît, quand des côtes arrivent, et quand elle en sort
  // (centre cherché par son nom, rayon agrandi) ; jamais pour un repère glissé qu'on a encore sous les yeux.
  $effect(() => {
    const lib = L;
    const m = map;
    if (!lib || !m) return;
    if (!circle) {
      circleSeen = null;
      return;
    }
    const { center, radiusKm, frame = null } = circle;
    const bounds = lib.latLng(center.lat, center.lon).toBounds(radiusKm * 2000);
    const view = m.getBounds();
    const fit =
      !circleSeen ||
      (frame !== null && frame !== circleSeen.frame) ||
      !view.contains([center.lat, center.lon]) ||
      (radiusKm !== circleSeen.radiusKm && !view.contains(bounds));
    circleSeen = { radiusKm, frame };
    if (fit) m.fitBounds(bounds, { padding: [12, 12] });
  });

  // Point de passage ajouté (recherche) ou côte choisie hors de la vue : départ, points et côte tiennent dans la carte.
  $effect(() => {
    const m = map;
    const last = vias.at(-1);
    const added = [...(last ? [[last.lat, last.lon] as [number, number]] : []), ...(imposed?.geometry ?? [])];
    if (!L || !m || selected || added.every((p) => m.getBounds().contains(p))) return;
    const places = [...(start ? [start] : []), ...vias].map((p): [number, number] => [p.lat, p.lon]);
    m.fitBounds([...places, ...(imposed?.geometry ?? [])], { padding: [48, 48], maxZoom: 15 });
  });
</script>

<div class="route-map" class:veiled={!!ways} bind:this={el} role="application" aria-label="Carte du parcours : clique pour placer un point">
  {#if loadError}<p class="meta failed">Carte indisponible : recharge la page.</p>{/if}
</div>

<style>
  .route-map { width: 100%; height: 100%; min-height: 300px; background: var(--sunken); }
  .failed { padding: 16px; }
  /* Masque : fond OSM pâli (comme un voile blanc à 50 %) pour que les chemins ressortent. */
  .route-map.veiled { background: #ffffff; }
  .route-map.veiled :global(.leaflet-tile-pane) { opacity: 0.5; }
  .route-map :global(.km-mark span) {
    display: grid; place-items: center; width: 18px; height: 18px; border-radius: 50%; box-sizing: border-box;
    background: #ffffff; color: #3e4542; border: 1.5px solid #e2571e; font: 700 9px/1 var(--font-text);
  }
  .route-map :global(.dir-arrow svg) { display: block; }
  /* numéros des propositions : carrés arrondis foncés, pour ne pas les confondre avec les bornes kilométriques (rondes) */
  .route-map :global(.route-pin span) {
    display: grid; place-items: center; width: 28px; height: 28px; border-radius: 8px; box-sizing: border-box;
    background: #1a1c1b; color: #ffffff; border: 2px solid #ffffff; font: 800 14px/1 var(--font-display);
    box-shadow: 0 1px 4px rgb(0 0 0 / 0.35); cursor: pointer;
  }
  .route-map :global(.route-pin.on span) { background: #e2571e; color: #1a0e06; }
  /* points de passage : ronds verts, pour ne pas les confondre avec les propositions (carrés noirs) */
  .route-map :global(.via-pin span) {
    display: grid; place-items: center; width: 26px; height: 26px; border-radius: 50%; box-sizing: border-box;
    background: var(--accent); color: var(--accent-text); border: 2px solid #ffffff; font: 800 13px/1 var(--font-display);
    box-shadow: 0 1px 4px rgb(0 0 0 / 0.35);
  }
  .route-map :global(.km-mark), .route-map :global(.dir-arrow), .route-map :global(.route-pin), .route-map :global(.via-pin), .route-map :global(.center-pin) { background: none; border: 0; }
  .route-map :global(.center-pin) { color: var(--accent); cursor: grab; }
  .route-map :global(.center-pin:not(.leaflet-marker-draggable)) { cursor: default; }
  .route-map :global(.center-pin:active) { cursor: grabbing; }
</style>
