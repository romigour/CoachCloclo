<script lang="ts">
  import { onDestroy, onMount, untrack } from "svelte";
  import {
    api, type Climb, type ClimbRef, type ClimbsRequest, type ClimbsResult, type Direction, type LatLon, type RouteRequest, type RouteResult, type WaysLayer,
  } from "../lib/api";
  import { climbLabels, climbRef, DEFAULT_FILTERS, pickClimbs, type ClimbSort } from "../lib/climbs";
  import { JobTracker } from "../lib/job.svelte";
  import {
    CLIMB_STEPS, decodeWays, directionTo, DIRECTIONS, distanceM, fmtKm, fmtShare, lengthM, mToProfileKm, profileKmToM, requestSummary,
    requestZone, sectorView, stepIndex, STEPS, VIA_MAX, type ImposedClimb,
    type ViaPoint,
  } from "../lib/parcours";
  import type { ParcoursTab } from "../lib/parcoursTabs";
  import Icon from "../components/Icon.svelte";
  import ClimbDetail from "../components/parcours/ClimbDetail.svelte";
  import ClimbList from "../components/parcours/ClimbList.svelte";
  import ClimbSearch from "../components/parcours/ClimbSearch.svelte";
  import ParcoursTabs from "../components/parcours/ParcoursTabs.svelte";
  import RouteForm from "../components/parcours/RouteForm.svelte";
  import RouteMap from "../components/parcours/RouteMap.svelte";
  import GradeLegend from "../components/parcours/GradeLegend.svelte";
  import JobProgress from "../components/parcours/JobProgress.svelte";
  import MapMenu from "../components/parcours/MapMenu.svelte";
  import PathsLegend from "../components/parcours/PathsLegend.svelte";
  import ProposalCard from "../components/parcours/ProposalCard.svelte";
  import SendToWatch from "../components/parcours/SendToWatch.svelte";
  import ElevationProfile from "../components/race/ElevationProfile.svelte";
  import { takePrefill } from "../lib/sessionRoute";

  /** Onglet ouvert ; la page reste la même de l'un à l'autre, avec une seule carte et un départ commun. */
  let { tab = "creer" }: { tab?: ParcoursTab } = $props();
  const discover = $derived(tab === "cotes");

  const START_KEY = "parcours.start";
  const START_NAME_KEY = "parcours.startName";
  /** Côte de la génération suivie (nom et tracé, que la demande n'a pas), gardée le temps de l'onglet comme elle. */
  const CLIMB_KEY = "parcours.climb";

  function savedStart(): LatLon | null {
    try {
      const p = JSON.parse(localStorage.getItem(START_KEY) ?? "null");
      return p && typeof p.lat === "number" && typeof p.lon === "number" ? { lat: p.lat, lon: p.lon } : null;
    } catch {
      return null;
    }
  }

  function savedStartName(): string | null {
    try {
      return localStorage.getItem(START_NAME_KEY);
    } catch {
      return null;
    }
  }

  function savedClimb(): ImposedClimb | null {
    try {
      return JSON.parse(sessionStorage.getItem(CLIMB_KEY) ?? "null");
    } catch {
      return null;
    }
  }
  function rememberClimb(climb: ImposedClimb | null) {
    try {
      if (climb) sessionStorage.setItem(CLIMB_KEY, JSON.stringify(climb));
      else sessionStorage.removeItem(CLIMB_KEY);
    } catch {
      // stockage indisponible : la côte ne sera plus nommée au retour sur la page
    }
  }

  let kind = $state<RouteRequest["kind"]>("loop");
  let distance = $state<number | null>(10);
  let elevation = $state<RouteRequest["elevation"]["mode"]>("flat");
  let dPlus = $state<number | null>(150);
  let start = $state<LatLon | null>(savedStart());
  let startName = $state<string | null>(savedStart() ? savedStartName() : null);
  let end = $state<LatLon | null>(null);
  let endName = $state<string | null>(null);
  /** Points de passage et direction : propres à la visite, jamais mémorisés. */
  let vias = $state.raw<ViaPoint[]>([]);
  let direction = $state<Direction | null>(null);
  /** Côte que le parcours doit monter, une seule à la fois ; elle compte comme un point de passage. */
  let imposed = $state.raw<ImposedClimb | null>(null);
  const full = $derived(vias.length + (imposed ? 1 : 0) >= VIA_MAX);
  let selectedId = $state<string | null>(null);
  /** Génération suivie ; sa demande est résumée au-dessus de la progression et des propositions. */
  const loops = new JobTracker<RouteRequest, RouteResult>({
    key: "parcours",
    start: api.parcoursStart,
    ondone: (done) => (selectedId = done.result?.proposals[0]?.id ?? null),
  });
  const job = $derived(loops.job);
  const lastRequest = $derived(loops.request);
  const running = $derived(loops.running);
  let cacheError = $state.raw<unknown>(null);

  // --- Découvrir les côtes ---
  const survey = new JobTracker<ClimbsRequest, ClimbsResult>({ key: "parcours.climbs", start: api.parcoursClimbs });
  /** Centre choisi à la place du départ, sans déplacer celui-ci. */
  let ownCenter = $state.raw<LatLon | null>(null);
  let ownCenterName = $state<string | null>(null);
  const center = $derived(ownCenter ?? start);
  let radius = $state(5);
  const found = $derived(survey.job?.status === "done" ? survey.job.result : null);
  const samePlace = (a: LatLon, b: LatLon) => a.lat === b.lat && a.lon === b.lon;
  const sameClimb = (a: ClimbRef, b: ClimbRef) => samePlace(a.bottom, b.bottom) && samePlace(a.top, b.top) && a.length_m === b.length_m;
  const SAME_PLACE_M = 50;
  /** Rien à montrer pour ce centre et ce rayon : une recherche est à lancer. */
  const dirty = $derived(
    !found || !center || !survey.request || survey.request.radius_km !== radius || !samePlace(survey.request.center, center),
  );
  let filters = $state.raw(DEFAULT_FILTERS);
  let sort = $state<ClimbSort>("near");
  const picked = $derived(pickClimbs(found?.climbs ?? [], filters, sort));
  const labels = $derived(climbLabels(picked.climbs));
  let climbId = $state<string | null>(null);
  /** Côte choisie, tant que les filtres la montrent. */
  const climb = $derived(picked.climbs.find((c) => c.id === climbId) ?? null);

  /** Les mêmes côtes que la liste, pour la carte. */
  const mapClimbs = $derived(
    picked.climbs.map((c) => ({ id: c.id, name: labels.get(c.id) ?? c.name, grade: c.grade, geometry: c.geometry })),
  );
  /** Zone de recherche ; `frame` change à l'arrivée de nouvelles côtes, et la carte s'y cadre. */
  const circle = $derived(center ? { center, radiusKm: radius, frame: found && survey.job ? survey.job.id : null } : null);

  function setCenter(p: LatLon, name: string | null = null) {
    ownCenter = { lat: p.lat, lon: p.lon };
    ownCenterName = name;
  }
  function centerOnStart() {
    ownCenter = null;
    ownCenterName = null;
  }
  function searchClimbs() {
    if (!center) return;
    cacheError = null;
    cacheNote = "";
    climbId = null;
    mapMenu = null;
    // Le serveur ne garde la couche des chemins que de sa dernière tâche.
    if (job && paths?.jobId !== job.id) paths = { jobId: job.id, layer: null };
    void survey.launch({ center: { lat: center.lat, lon: center.lon }, radius_km: radius });
  }
  let cacheNote = $state("");
  let menuOpen = $state(false);
  let menuEl = $state<HTMLDivElement>();
  let menuButton = $state<HTMLButtonElement>();

  /** Le menu Options se ferme au clic ailleurs, sur Échap (le focus revient au bouton) et quand le focus le quitte. */
  function outsideMenu(e: PointerEvent) {
    if (menuOpen && menuEl && !menuEl.contains(e.target as Node)) menuOpen = false;
  }
  function menuKeys(e: KeyboardEvent) {
    if (e.key !== "Escape" || !menuOpen) return;
    e.preventDefault();
    menuOpen = false;
    menuButton?.focus();
  }
  function menuFocusOut(e: FocusEvent) {
    if (menuEl && !menuEl.contains(e.relatedTarget as Node | null)) menuOpen = false;
  }
  /** Points de passage de la dernière demande avec leurs noms (sans nom au retour sur la page). */
  let lastVias = $state.raw<ViaPoint[]>([]);
  let lastClimb = $state.raw<ImposedClimb | null>(null);
  /** Retour au formulaire (« Modifier ») alors que des propositions sont affichées. */
  let editing = $state(false);

  /** Liste vide, toujours la même : la carte n'est pas redessinée pour rien. */
  const NONE: never[] = [];
  const shownEnd = $derived(kind === "a_to_b" ? end : null);
  /** Couche des chemins du générateur : chargée à la première activation, pour le job qui l'a produite
   * (`layer` null : introuvable, le bouton disparaît). */
  let pathsOn = $state(false);
  let paths = $state.raw<{ jobId: string; layer: WaysLayer | null } | null>(null);
  const proposals = $derived(job?.status === "done" ? (job.result?.proposals ?? []) : []);
  const pathsAvailable = $derived(
    !running && !!job && job.ways === true && (job.status === "done" || job.status === "error")
      && !(paths?.jobId === job.id && paths.layer === null),
  );
  const shownWays = $derived(pathsOn && pathsAvailable && job && paths?.jobId === job.id ? paths.layer : null);

  async function togglePaths() {
    if (pathsOn) {
      pathsOn = false;
      return;
    }
    const id = job?.id;
    if (!id) return;
    pathsOn = true;
    if (paths?.jobId === id) return;
    try {
      const layer = decodeWays(await api.parcoursWays(id));
      if (job?.id === id) paths = { jobId: id, layer };
    } catch {
      // job remplacé ou serveur relancé : la couche n'existe plus, sans message
      if (job?.id === id) {
        paths = { jobId: id, layer: null };
        pathsOn = false;
      }
    }
  }
  const selectedIndex = $derived(proposals.findIndex((p) => p.id === selectedId));
  const selected = $derived(proposals[selectedIndex] ?? null);
  const profile = $derived(selected ? selected.profile.map((p): [number, number] => [p.km, p.ele_m]) : null);
  /** Tracé dont on voit le profil : la proposition ou la côte choisie. */
  const traced = $derived(discover ? climb : selected);
  // Km survolé (profil ou tracé sur la carte), rattaché à son tracé : en changer l'efface.
  let hover = $state<{ id: string; km: number } | null>(null);
  const hoverKm = $derived(hover && hover.id === traced?.id ? hover.km : null);
  const geometryM = $derived(traced ? lengthM(traced.geometry) : 0);
  const profileTotalKm = $derived(traced?.profile.at(-1)?.km ?? 0);
  function hoverAt(km: number | null) {
    // sans profil d'altitude, rien à situer : pas de point
    hover = km === null || !traced || profileTotalKm <= 0 ? null : { id: traced.id, km };
  }
  const mode = $derived<"form" | "running" | "results">(
    running ? "running" : job?.status === "done" && !editing ? "results" : "form",
  );
  const summary = $derived(lastRequest ? requestSummary(lastRequest) : null);
  /** Ce que montre la carte : la saisie en cours, ou la demande dont on suit ou regarde le résultat. */
  const shown = $derived(
    mode === "form" || !lastRequest
      ? { kind, distance_km: distance, vias, direction, climb: imposed }
      : { kind: lastRequest.kind, distance_km: lastRequest.distance_km, vias: lastVias, direction: lastRequest.direction, climb: lastClimb },
  );
  const shownLoop = $derived(
    shown.kind === "loop" && typeof shown.distance_km === "number" && shown.distance_km >= 3 && shown.distance_km <= 60,
  );
  const zone = $derived(
    shownLoop && start
      ? requestZone({ start, distance_km: shown.distance_km, via: shown.vias, direction: shown.direction, climb: shown.climb?.ref })
      : null,
  );
  const sector = $derived(shownLoop ? sectorView(shown.direction, shown.distance_km) : null);
  /** Points d'intérêt visés par la dernière demande : avec des points de passage ou une côte, ils sont seulement indiqués. */
  const poisAsked = $derived(!!lastRequest?.pois && !lastRequest.via?.length && !lastRequest.climb);
  const conforming = $derived(proposals.filter((p) => p.conforming).length);
  /** Tâche suivie dans l'onglet ouvert. */
  const steps = $derived(discover ? CLIMB_STEPS : STEPS);
  const step = $derived(Math.max(stepIndex(discover ? survey.job : job, steps), 0));
  const hint = $derived.by(() => {
    if (discover) return center ? "Glisse le repère pour explorer ailleurs" : "Clique sur la carte pour placer le centre";
    if (!start) return "Clique sur la carte pour placer le départ";
    if (kind === "a_to_b" && !end) return "Clique sur la carte pour placer l'arrivée";
    return "Clique sur la carte : passer par là, partir de là…";
  });
  const errorText = $derived.by(() => {
    const { error, job } = discover ? survey : loops;
    const raised = cacheError ?? error;
    if (raised) return raised instanceof Error ? raised.message : "Erreur inattendue";
    if (job?.status === "error") return job.error ?? (discover ? "La recherche a échoué" : "La génération a échoué");
    if (job?.status === "cancelled") return discover ? "Recherche annulée" : "Génération annulée";
    return "";
  });

  function setStart(p: LatLon, name: string | null = null) {
    start = p;
    startName = name;
    try {
      localStorage.setItem(START_KEY, JSON.stringify(p));
      if (name) localStorage.setItem(START_NAME_KEY, name);
      else localStorage.removeItem(START_NAME_KEY);
    } catch {
      // stockage indisponible (navigation privée) : le départ n'est simplement pas mémorisé
    }
  }

  /** Lieu choisi, ou premiers clics sur la carte : le départ, ou l'arrivée d'un aller simple dont le départ est placé. */
  function pick(p: LatLon, name?: string) {
    if (kind === "a_to_b" && start) {
      end = p;
      endName = name ?? null;
    } else setStart(p, name ?? null);
  }

  function addVia(p: LatLon, name: string | null = null) {
    if (!full) vias = [...vias, { lat: p.lat, lon: p.lon, name }];
  }

  // --- clic sur la carte : départ (et arrivée) à poser, puis menu ---
  let mapMenu = $state.raw<{ p: LatLon; x: number; y: number } | null>(null);
  let mapMenuEl = $state<HTMLDivElement>();
  let mapEl = $state<HTMLDivElement>();
  /** L'appui sur la carte a fermé le menu : le clic qui suit n'en rouvre pas un autre. */
  let menuClosed = false;
  $effect(() => {
    void tab;
    untrack(() => (mapMenu = null)); // ses actions sont celles de l'autre onglet
  });

  function pressed(e: PointerEvent) {
    outsideMenu(e);
    const at = e.target as Node;
    const closes = !!mapMenu && !mapMenuEl?.contains(at);
    menuClosed = closes && !!mapEl?.contains(at);
    if (closes) mapMenu = null;
  }

  function clickMap(p: LatLon, at: { x: number; y: number }) {
    if (mapMenu || menuClosed) {
      mapMenu = null;
      menuClosed = false;
      return;
    }
    if (discover) {
      if (survey.running) return;
      if (center) mapMenu = { p, ...at };
      else setCenter(p);
      return;
    }
    if (running) return;
    if (!start || (kind === "a_to_b" && !end)) {
      if (mode === "results") editing = true;
      pick(p);
    } else mapMenu = { p, ...at };
  }

  const menuTitle = $derived.by(() => {
    const from = discover ? center : start;
    if (!mapMenu || !from) return "";
    const km = distanceM([from.lat, from.lon], [mapMenu.p.lat, mapMenu.p.lon]) / 1000;
    return `À ${fmtKm(km)} du ${discover ? "centre" : "départ"}`;
  });
  const menuItems = $derived.by(() => {
    if (!mapMenu) return [];
    if (discover) {
      return [
        { key: "climbs", label: "Centrer ici", icon: "mountain" as const },
        { key: "start", label: "Partir d'ici", icon: "locate" as const, disabled: running },
      ];
    }
    if (!start) return [];
    const side = DIRECTIONS.find((d) => d.key === directionTo(start!, mapMenu!.p))!;
    return [
      { key: "via", label: "Passer par ici", icon: "pin" as const, disabled: full },
      { key: "start", label: "Partir d'ici", icon: "locate" as const },
      kind === "loop"
        ? { key: "direction", label: `Aller de ce côté · ${side.label.toLowerCase()}`, icon: "compass" as const }
        : { key: "end", label: "Arriver ici", icon: "flag" as const },
      { key: "climbs", label: "Côtes autour d'ici", icon: "mountain" as const },
    ];
  });

  /** Ferme le menu ; le focus revient à la carte. */
  function closeMapMenu() {
    mapMenu = null;
    mapEl?.querySelector<HTMLElement>("[role='application']")?.focus({ preventScroll: true });
  }

  function choose(key: string) {
    const p = mapMenu?.p;
    closeMapMenu();
    if (!p) return;
    if (key === "climbs") {
      setCenter(p);
      location.hash = "#/parcours/cotes";
      return;
    }
    if (key !== "start" && !start) return;
    // De retour sur la page, le formulaire est vide : repartir des points que la carte montre.
    if (mode === "results" && !vias.length && !imposed) {
      vias = lastVias;
      imposed = lastClimb;
    }
    if (key === "via") addVia(p);
    else if (key === "start") setStart(p);
    else if (key === "direction") direction = directionTo(start!, p);
    else {
      end = p;
      endName = null;
    }
    if (mode === "results") editing = true; // la demande change : retour au formulaire, propositions gardées
  }

  function reset() {
    vias = [];
    imposed = null;
    start = null;
    startName = null;
    end = null;
    endName = null;
    try {
      localStorage.removeItem(START_KEY);
      localStorage.removeItem(START_NAME_KEY);
    } catch {
      // rien à effacer
    }
  }

  function browse(by: number) {
    if (!proposals.length) return;
    selectedId = proposals[(selectedIndex + by + proposals.length) % proposals.length].id;
  }

  /** Points d'une demande, avec les noms connus du formulaire. */
  const named = (via: LatLon[] = []): ViaPoint[] =>
    via.map(({ lat, lon }) => ({ lat, lon, name: [...vias, ...lastVias].find((v) => v.lat === lat && v.lon === lon)?.name ?? null }));

  /** Même demande, à la distance qu'il faut pour passer par tous les points. */
  function retryAt(km: number) {
    if (!lastRequest) return;
    distance = km;
    generate({ ...lastRequest, distance_km: km });
  }

  /** Bas de la côte demandée, quand elle est trop loin et qu'en partir aiderait (pas s'il est déjà le départ, à 50 m près). */
  const climbBottom = $derived.by(() => {
    const bottom = lastRequest?.climb?.bottom;
    if (!bottom || !job?.result?.too_far) return null;
    const { start } = lastRequest!;
    return distanceM([start.lat, start.lon], [bottom.lat, bottom.lon]) > SAME_PLACE_M ? bottom : null;
  });
  /** Même demande, en partant du bas de la côte (on s'y rend autrement). */
  function startFromClimb(bottom: LatLon) {
    if (!lastRequest) return;
    setStart(bottom, lastClimb ? `Bas de la côte (${lastClimb.name})` : "Bas de la côte");
    generate({ ...lastRequest, start: { lat: bottom.lat, lon: bottom.lon } });
  }

  /** « Boucle qui y passe » : la côte choisie rejoint le formulaire, rien n'est lancé. */
  function impose(c: Climb) {
    imposed = { ref: climbRef(c), name: c.name, grade: c.grade, geometry: c.geometry };
    kind = "loop";
    editing = true;
    location.hash = "#/parcours";
  }

  function generate(req: RouteRequest) {
    cacheError = null;
    selectedId = null;
    cacheNote = "";
    editing = false;
    pathsOn = false;
    paths = null;
    lastVias = named(req.via);
    if (!req.climb) lastClimb = null;
    else if (imposed && sameClimb(imposed.ref, req.climb)) lastClimb = imposed;
    rememberClimb(lastClimb);
    mapMenu = null;
    void loops.launch(req);
  }

  async function clearCache() {
    menuOpen = false;
    cacheNote = "";
    cacheError = null;
    try {
      await api.parcoursClearCache();
      cacheNote = "Cache des zones vidé";
    } catch (e) {
      cacheError = e;
    }
  }

  onMount(() => {
    // Arrivée depuis une séance : distance et dénivelé réglés, formulaire affiché même sur des propositions.
    const prefill = takePrefill();
    if (prefill) {
      kind = "loop";
      distance = prefill.distance_km;
      if (prefill.d_plus_m) {
        elevation = "target";
        dPlus = prefill.d_plus_m;
      } else elevation = "flat";
      editing = true;
    }
    loops.resume();
    lastVias = named(loops.request?.via);
    if (loops.request?.climb) lastClimb = savedClimb();
    survey.resume();
    const last = survey.request;
    if (last) {
      radius = last.radius_km;
      if (!start || !samePlace(last.center, start)) setCenter(last.center);
    }
  });

  onDestroy(() => {
    loops.destroy();
    survey.destroy();
  });
</script>

<svelte:window onpointerdown={pressed} />

<header class="page-head">
  <div>
    <p class="eyebrow">Générateur</p>
    <h1>Parcours</h1>
  </div>
  <div class="head-tools">
    {#if cacheNote}<span class="meta" role="status">{cacheNote}</span>{/if}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="menu" bind:this={menuEl} onkeydown={menuKeys} onfocusout={menuFocusOut}>
      <button
        type="button"
        class="menu-toggle"
        class:open={menuOpen}
        aria-expanded={menuOpen}
        aria-controls="parcours-options"
        bind:this={menuButton}
        onclick={() => (menuOpen = !menuOpen)}
      >
        <Icon name="settings" />Options
      </button>
      {#if menuOpen}
        <div class="menu-pop" id="parcours-options">
          <a class="button small ghost" href="#/parcours/packs" onclick={() => (menuOpen = false)}>Packs de cartes…</a>
          <button type="button" class="small ghost" onclick={clearCache} disabled={running || survey.running}>Vider le cache des zones</button>
        </div>
      {/if}
    </div>
  </div>
</header>

<ParcoursTabs {tab} />

<div class="wrap">
<div class="workspace">
  <section class="panel" aria-label={discover ? "Recherche de côtes" : "Réglages et propositions"}>
    {#if errorText}<p class="notice error" role="alert">{errorText}</p>{/if}

    {#if !discover && mode === "form" && editing && proposals.length}
      <button type="button" class="ghost back" onclick={() => (editing = false)}>
        <Icon name="prev" />Revenir aux {proposals.length} propositions
      </button>
    {/if}

    <div class="form-wrap" hidden={discover || mode !== "form"}>
      <RouteForm
        bind:kind
        bind:distance
        bind:elevation
        bind:dPlus
        bind:direction
        {vias}
        climb={imposed}
        {start}
        end={shownEnd}
        {startName}
        endName={kind === "a_to_b" ? endName : null}
        busy={running}
        onpick={pick}
        onstart={(p) => setStart(p)}
        onaddvia={addVia}
        onremovevia={(i) => (vias = vias.filter((_, n) => n !== i))}
        onremoveclimb={() => (imposed = null)}
        onreset={reset}
        ongenerate={generate}
      />
    </div>

    {#if discover}
      <div class="pane">
        <ClimbSearch
          {center}
          centerName={ownCenter ? ownCenterName : "Ton départ"}
          bind:radius
          {dirty}
          busy={survey.running}
          oncenter={setCenter}
          onreset={ownCenter && start ? centerOnStart : undefined}
          onsearch={searchClimbs}
        />
        {#if survey.running}
          <JobProgress job={survey.job} steps={CLIMB_STEPS} title="Recherche en cours" />
          <p class="tip">Tu peux changer de page : la recherche continue et les côtes t'attendront ici.</p>
        {:else if found && survey.request}
          {#if found.climbs.length}
            <ClimbList
              climbs={picked.climbs}
              {labels}
              fallback={picked.fallback}
              radiusKm={survey.request.radius_km}
              bind:filters
              bind:sort
              selected={climb?.id ?? null}
              onselect={(id) => (climbId = id)}
            />
          {:else}
            <p class="empty-note">{found.message ?? "Aucune côte par ici."}</p>
          {/if}
        {/if}
      </div>
    {:else if mode === "running"}
      <div class="pane">
        {#if summary}
          <div class="request">
            <span class="what"><strong>{summary.title}</strong><span>{summary.detail}</span></span>
          </div>
        {/if}
        <JobProgress {job} steps={STEPS} title="Génération en cours" />
        <p class="tip">Tu peux changer de page : la génération continue et les propositions t'attendront ici.</p>
      </div>
    {:else if mode === "results"}
      <div class="pane">
        {#if summary}
          <div class="request">
            <span class="what"><strong>{summary.title}</strong><span>{summary.detail}</span></span>
            <button type="button" class="ghost edit" onclick={() => (editing = true)}><Icon name="edit" size={16} />Modifier</button>
          </div>
        {:else}
          <button type="button" class="ghost edit" onclick={() => (editing = true)}><Icon name="edit" size={16} />Nouvelle recherche</button>
        {/if}
        {#if job?.result?.notice}<p class="notice info">{job.result.notice}</p>{/if}
        {#if proposals.length}
          <div class="list-head">
            <h2>{proposals.length} proposition{proposals.length > 1 ? "s" : ""}</h2>
            <span class="meta">{conforming} conforme{conforming > 1 ? "s" : ""}</span>
          </div>
          <div class="cards" role="group" aria-label="Propositions">
            {#each proposals as p, i (p.id)}
              <ProposalCard proposal={p} index={i} selected={p.id === selectedId} onselect={() => (selectedId = p.id)} {poisAsked} />
            {/each}
          </div>
        {:else}
          <p class="empty-note">{job?.result?.message ?? "Aucune proposition pour cette demande."}</p>
          <div class="retry">
            {#if lastRequest && job?.result?.min_distance_km}
              {@const km = job.result.min_distance_km}
              <button type="button" class="primary" onclick={() => retryAt(km)}>
                Passer à {km.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} km
              </button>
            {/if}
            {#if climbBottom}
              <button type="button" class:primary={!job?.result?.min_distance_km} onclick={() => startFromClimb(climbBottom)}>Partir du bas de la côte</button>
            {/if}
          </div>
        {/if}
      </div>
    {/if}
  </section>

  <div class="mapcol">
    <div class="map" bind:this={mapEl}>
      <RouteMap {start} end={discover ? null : shownEnd} proposals={discover ? NONE : proposals} selected={discover ? null : selectedId}
        zone={discover ? null : zone} vias={discover ? NONE : shown.vias} sector={discover ? null : sector}
        onpick={clickMap} onmove={() => (mapMenu = null)} onselect={(id) => (selectedId = id)}
        cursorM={hoverKm === null ? null : profileKmToM(hoverKm, profileTotalKm, geometryM)}
        onhover={(m) => hoverAt(m === null ? null : mToProfileKm(m, geometryM, profileTotalKm))} ways={discover ? null : shownWays}
        climbs={discover ? mapClimbs : NONE} climb={discover ? (climb?.id ?? null) : null} circle={discover ? circle : null}
        imposed={discover ? null : shown.climb}
        onclimb={(id) => (climbId = id)} oncircle={survey.running ? undefined : (p) => setCenter(p)} />
      {#if pathsAvailable && !discover}
        <div class="paths-ctl">
          <button type="button" class="paths-toggle" class:on={pathsOn} aria-pressed={pathsOn} onclick={togglePaths}>Chemins</button>
          {#if shownWays}<PathsLegend />{/if}
        </div>
      {/if}
      {#if discover && mapClimbs.length}<div class="legend"><GradeLegend /></div>{/if}
      {#if mapMenu}
        <div bind:this={mapMenuEl}>
          {#key mapMenu}
            <MapMenu x={mapMenu.x} y={mapMenu.y} title={menuTitle} items={menuItems} onselect={choose} onclose={closeMapMenu} />
          {/key}
        </div>
      {/if}
      {#if discover ? !survey.running : mode === "form"}
        <p class="map-hint"><Icon name="pointer" size={16} />{hint}</p>
      {:else if discover || mode === "running"}
        <div class="map-progress" aria-hidden="true">
          <span>Étape {step + 1} sur {steps.length}</span>
          <span class="bar"><span style:width="{((step + 0.5) / steps.length) * 100}%"></span></span>
        </div>
      {/if}
    </div>

    {#if discover && climb}
      <ClimbDetail {climb} label={labels.get(climb.id) ?? climb.name} {hoverKm} onhover={hoverAt}>
        {#snippet actions()}
          {@const blocked = vias.length >= VIA_MAX}
          <button type="button" class="primary" disabled={blocked} onclick={() => impose(climb)}><Icon name="loop" />Boucle qui y passe</button>
          {#if blocked}<p class="meta">{VIA_MAX} points de passage au plus : retires-en un</p>{/if}
        {/snippet}
      </ClimbDetail>
    {:else if selected && job && !discover}
      <section class="detail" aria-label="Proposition choisie">
        <div class="detail-head">
          <div class="title">
            <span class="eyebrow">Proposition {selectedIndex + 1}</span>
            <strong>{fmtKm(selected.distance_km)}</strong>
          </div>
          <div class="stat"><strong>{selected.d_plus_m} m</strong><span>D+</span></div>
          <div class="stat"><strong>{selected.d_minus_m} m</strong><span>D−</span></div>
          <div class="stat"><strong>{fmtShare(selected.car_free_share)}</strong><span>sans voiture</span></div>
          {#if proposals.length > 1}
            <div class="nav-btns">
              <button type="button" class="square" aria-label="Proposition précédente" onclick={() => browse(-1)}><Icon name="prev" /></button>
              <button type="button" class="square" aria-label="Proposition suivante" onclick={() => browse(1)}><Icon name="next" /></button>
            </div>
          {/if}
          <a class="button primary gpx" href={api.parcoursGpxUrl(job.id, selected.id)} download><Icon name="download" />Télécharger le GPX</a>
          {#key `${job.id}/${selected.id}`}<SendToWatch jobId={job.id} proposal={selected} />{/key}
        </div>
        <ElevationProfile {profile} segments={[]} stations={[]} height="130px" cursorKm={hoverKm} onhover={hoverAt} />
      </section>
    {/if}
  </div>
</div>
</div>

<style>
  .head-tools { display: flex; align-items: center; gap: 10px; }
  .menu { position: relative; }
  /* même allure que les autres boutons d'en-tête (.head-link) : bordé, discret */
  .menu-toggle { padding: 0 16px; background: transparent; color: var(--text-2); }
  .menu-toggle:hover:not(:disabled), .menu-toggle.open { background: var(--surface); color: var(--text); }
  .menu-pop {
    position: absolute; right: 0; top: calc(100% + 6px); z-index: 1200; padding: 6px; min-width: 220px;
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px; box-shadow: 0 6px 20px rgb(0 0 0 / 0.14);
  }
  .menu-pop { display: flex; flex-direction: column; gap: 2px; }
  .menu-pop button, .menu-pop .button { width: 100%; box-sizing: border-box; justify-content: flex-start; }
  /* lien en forme de petit bouton discret (comme button.small.ghost) */
  .menu-pop .button {
    min-height: 32px; padding: 0 10px; border-radius: 8px; font-weight: 500; font-size: 13px;
    background: transparent; color: var(--text-2);
  }

  /* panneau + carte côte à côte ; empilés (carte d'abord) quand la place manque */
  .wrap { container-type: inline-size; }
  .workspace {
    display: grid; grid-template-columns: minmax(290px, 360px) minmax(0, 1fr); height: max(600px, calc(100vh - 205px));
    background: var(--surface); border: 1px solid var(--border); border-radius: 18px; overflow: hidden;
  }
  .panel { min-width: 0; min-height: 0; display: flex; flex-direction: column; border-right: 1px solid var(--border); overflow-y: auto; }
  .form-wrap { flex: 1 0 auto; display: flex; flex-direction: column; }
  .form-wrap[hidden] { display: none; }
  .notice.info { background: var(--accent-soft); }
  .notice { margin: 16px 20px 0; padding: 10px 14px; border-radius: 10px; background: var(--danger-soft); font-size: 13px; }
  .back { align-self: flex-start; margin: 12px 8px 0; border-color: transparent; color: var(--accent); }

  .pane { padding: 20px; display: flex; flex-direction: column; gap: 16px; }
  .request { display: flex; align-items: center; gap: 10px; padding: 10px 6px 10px 14px; border-radius: 12px; background: var(--sunken); }
  .request .what { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; line-height: 1.35; }
  .request .what span { font-size: 13px; color: var(--text-2); }
  .edit { flex: none; border-color: transparent; color: var(--accent); padding: 0 12px; }
  .pane > .edit { align-self: flex-start; }

  .list-head { display: flex; justify-content: space-between; align-items: baseline; }
  .list-head h2 { font-size: 18px; font-weight: 800; }
  .cards { display: flex; flex-direction: column; gap: 8px; }
  .retry { display: flex; flex-wrap: wrap; gap: 8px; }
  .retry:empty { display: none; }
  .empty-note { padding: 14px; border-radius: 12px; background: var(--sunken); }

  .mapcol { min-width: 0; min-height: 0; display: flex; flex-direction: column; overflow-y: auto; }
  .map { position: relative; flex: 1 1 auto; min-height: 320px; }
  .map > :global(.route-map) { position: absolute; inset: 0; }
  .paths-ctl {
    position: absolute; top: 12px; right: 12px; z-index: 900;
    display: flex; flex-direction: column; align-items: flex-end; gap: 8px;
  }
  .paths-toggle {
    padding: 7px 14px; border-radius: 999px; border: 1px solid var(--border); cursor: pointer;
    background: var(--surface); color: var(--text-2); font-size: 13px; font-weight: 600; box-shadow: 0 4px 14px rgb(0 0 0 / 0.14);
  }
  .paths-toggle.on { background: var(--accent); color: var(--accent-text); border-color: var(--accent); }
  .legend { position: absolute; left: 12px; bottom: 12px; z-index: 900; pointer-events: none; }
  .map-hint {
    position: absolute; top: 12px; left: 60px; max-width: calc(100% - 76px); box-sizing: border-box; z-index: 900; pointer-events: none;
    display: flex; align-items: center; gap: 8px; padding: 8px 14px; border-radius: 999px;
    background: #1a1c1b; color: #ffffff; font-size: 13px; font-weight: 500; box-shadow: 0 4px 14px rgb(0 0 0 / 0.18);
  }
  .map-progress {
    position: absolute; left: 50%; bottom: 28px; transform: translateX(-50%); z-index: 900;
    width: min(360px, calc(100% - 32px)); box-sizing: border-box; display: flex; flex-direction: column; gap: 8px;
    padding: 12px 16px; border-radius: 14px; background: var(--surface); box-shadow: 0 6px 24px rgb(0 0 0 / 0.14);
    font-size: 13px; color: var(--text-2);
  }
  .map-progress .bar { display: block; height: 6px; border-radius: 3px; background: var(--sunken); overflow: hidden; }
  .map-progress .bar span { display: block; height: 100%; border-radius: 3px; background: var(--accent); transition: width 0.4s; }

  .detail { flex: none; padding: 12px 18px 6px; border-top: 1px solid var(--border); }
  /* boutons serrés entre eux (10 px) ; stats et groupe de boutons aérés par une marge */
  .detail-head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  .detail-head > .stat, .detail-head > .nav-btns, .detail-head > .stat + .gpx { margin-left: 10px; }
  .detail-head > .title + .stat { margin-left: 0; } /* en étroit, la 1re stat ouvre la ligne */
  .detail-head .title { display: flex; flex-direction: column; line-height: 1.2; margin-right: auto; }
  .detail-head .eyebrow { font-size: 12px; font-weight: 600; color: var(--muted); }
  .detail-head .title strong { font-family: var(--font-display); font-size: 20px; font-weight: 800; }
  .stat { display: flex; flex-direction: column; line-height: 1.2; }
  .stat strong { font-family: var(--font-display); font-size: 17px; }
  .stat span { font-size: 12px; color: var(--muted); }
  .nav-btns { display: flex; gap: 6px; }
  .gpx { background: var(--accent); color: var(--accent-text); border-color: var(--accent); padding: 0 18px; }
  .gpx:hover { background: var(--accent-strong); color: var(--accent-text); }

  @container (max-width: 680px) {
    .workspace { grid-template-columns: minmax(0, 1fr); height: auto; }
    .panel { overflow: visible; border-right: 0; border-top: 1px solid var(--border); order: 2; }
    .mapcol { order: 1; }
    .map { flex: none; height: 380px; min-height: 0; }
    .map-hint { font-size: 12px; }
    .detail-head .title { margin-right: 0; flex: 1 1 100%; }
    .gpx { flex: 1 1 100%; }
  }
</style>
