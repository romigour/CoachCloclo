<script lang="ts">
  import { onDestroy, onMount } from "svelte";
  import { api, ApiError, type Direction, type JobState, type LatLon, type RouteRequest, type WaysLayer } from "../lib/api";
  import {
    decodeWays, directionTo, DIRECTIONS, distanceM, fmtKm, fmtShare, lengthM, mToProfileKm, profileKmToM, requestSummary,
    requestZone, sectorView, STAGES, STEPS, VIA_MAX, type ViaPoint,
  } from "../lib/parcours";
  import Icon from "../components/Icon.svelte";
  import RouteForm from "../components/parcours/RouteForm.svelte";
  import RouteMap from "../components/parcours/RouteMap.svelte";
  import MapMenu from "../components/parcours/MapMenu.svelte";
  import PathsLegend from "../components/parcours/PathsLegend.svelte";
  import ProposalCard from "../components/parcours/ProposalCard.svelte";
  import SendToWatch from "../components/parcours/SendToWatch.svelte";
  import ElevationProfile from "../components/race/ElevationProfile.svelte";
  import { takePrefill } from "../lib/sessionRoute";

  const START_KEY = "parcours.start";
  const START_NAME_KEY = "parcours.startName";
  /** Génération suivie, gardée le temps de l'onglet : revenir sur la page reprend le suivi. */
  const JOB_KEY = "parcours.job";
  /** Demande de la génération suivie, pour la résumer au retour sur la page. */
  const REQUEST_KEY = "parcours.request";

  function savedJob(): string | null {
    try {
      return sessionStorage.getItem(JOB_KEY);
    } catch {
      return null;
    }
  }

  function rememberJob(id: string | null) {
    try {
      if (id) {
        sessionStorage.setItem(JOB_KEY, id);
        if (lastRequest) sessionStorage.setItem(REQUEST_KEY, JSON.stringify(lastRequest));
      } else {
        sessionStorage.removeItem(JOB_KEY);
        sessionStorage.removeItem(REQUEST_KEY);
      }
    } catch {
      // stockage indisponible : le suivi ne survivra pas à un changement de page
    }
  }

  function savedRequest(): RouteRequest | null {
    try {
      return JSON.parse(sessionStorage.getItem(REQUEST_KEY) ?? "null");
    } catch {
      return null;
    }
  }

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
  let job = $state<JobState | null>(null);
  let starting = $state(false);
  let error = $state<unknown>(null);
  let selectedId = $state<string | null>(null);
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
  /** Dernière demande envoyée : résumée au-dessus de la progression et des propositions. */
  let lastRequest = $state<RouteRequest | null>(null);
  /** Ses points de passage avec leurs noms (sans nom au retour sur la page). */
  let lastVias = $state.raw<ViaPoint[]>([]);
  /** Retour au formulaire (« Modifier ») alors que des propositions sont affichées. */
  let editing = $state(false);

  const shownEnd = $derived(kind === "a_to_b" ? end : null);
  /** Couche des chemins du générateur : chargée à la première activation, pour le job qui l'a produite
   * (`layer` null : introuvable, le bouton disparaît). */
  let pathsOn = $state(false);
  let paths = $state.raw<{ jobId: string; layer: WaysLayer | null } | null>(null);
  const running = $derived(starting || job?.status === "running");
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
  // Km survolé (profil ou tracé sur la carte), rattaché à sa proposition : changer de proposition l'efface.
  let hover = $state<{ id: string; km: number } | null>(null);
  const hoverKm = $derived(hover && hover.id === selectedId ? hover.km : null);
  const geometryM = $derived(selected ? lengthM(selected.geometry) : 0);
  const profileTotalKm = $derived(selected?.profile.at(-1)?.km ?? 0);
  function hoverAt(km: number | null) {
    // sans profil d'altitude, rien à situer : pas de point
    hover = km === null || !selectedId || profileTotalKm <= 0 ? null : { id: selectedId, km };
  }
  const mode = $derived<"form" | "running" | "results">(
    running ? "running" : job?.status === "done" && !editing ? "results" : "form",
  );
  const summary = $derived(lastRequest ? requestSummary(lastRequest) : null);
  /** Ce que montre la carte : la saisie en cours, ou la demande dont on suit ou regarde le résultat. */
  const shown = $derived(
    mode === "form" || !lastRequest
      ? { kind, distance_km: distance, vias, direction }
      : { kind: lastRequest.kind, distance_km: lastRequest.distance_km, vias: lastVias, direction: lastRequest.direction },
  );
  const shownLoop = $derived(
    shown.kind === "loop" && typeof shown.distance_km === "number" && shown.distance_km >= 3 && shown.distance_km <= 60,
  );
  const zone = $derived(
    shownLoop && start
      ? requestZone({ start, distance_km: shown.distance_km, via: shown.vias, direction: shown.direction })
      : null,
  );
  const sector = $derived(shownLoop ? sectorView(shown.direction, shown.distance_km) : null);
  /** Points d'intérêt visés par la dernière demande : avec des points de passage, ils sont seulement indiqués. */
  const poisAsked = $derived(!!lastRequest?.pois && !lastRequest.via?.length);
  const conforming = $derived(proposals.filter((p) => p.conforming).length);
  const stepIndex = $derived(job?.status === "running" && job.stage ? STEPS.findIndex((s) => s.key === job!.stage) : -1);
  const hint = $derived.by(() => {
    if (!start) return "Clique sur la carte pour placer le départ";
    if (kind === "a_to_b" && !end) return "Clique sur la carte pour placer l'arrivée";
    return "Clique sur la carte : passer par là, partir de là…";
  });
  const errorText = $derived.by(() => {
    if (error) return error instanceof Error ? error.message : "Erreur inattendue";
    if (job?.status === "error") return job.error ?? "La génération a échoué";
    if (job?.status === "cancelled") return "Génération annulée";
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
    if (vias.length < VIA_MAX) vias = [...vias, { lat: p.lat, lon: p.lon, name }];
  }

  // --- clic sur la carte : départ (et arrivée) à poser, puis menu ---
  let mapMenu = $state.raw<{ p: LatLon; x: number; y: number } | null>(null);
  let mapMenuEl = $state<HTMLDivElement>();
  let mapEl = $state<HTMLDivElement>();
  /** L'appui sur la carte a fermé le menu : le clic qui suit n'en rouvre pas un autre. */
  let menuClosed = false;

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
    if (running) return;
    if (!start || (kind === "a_to_b" && !end)) {
      if (mode === "results") editing = true;
      pick(p);
    } else mapMenu = { p, ...at };
  }

  const menuTitle = $derived(
    mapMenu && start ? `À ${fmtKm(distanceM([start.lat, start.lon], [mapMenu.p.lat, mapMenu.p.lon]) / 1000)} du départ` : "",
  );
  const menuItems = $derived.by(() => {
    if (!mapMenu || !start) return [];
    const side = DIRECTIONS.find((d) => d.key === directionTo(start!, mapMenu!.p))!;
    return [
      { key: "via", label: "Passer par ici", icon: "pin" as const, disabled: vias.length >= VIA_MAX },
      { key: "start", label: "Partir d'ici", icon: "locate" as const },
      kind === "loop"
        ? { key: "direction", label: `Aller de ce côté · ${side.label.toLowerCase()}`, icon: "compass" as const }
        : { key: "end", label: "Arriver ici", icon: "flag" as const },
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
    if (!p || !start) return;
    // De retour sur la page, le formulaire est vide : repartir des points que la carte montre.
    if (mode === "results" && !vias.length) vias = lastVias;
    if (key === "via") addVia(p);
    else if (key === "start") setStart(p);
    else if (key === "direction") direction = directionTo(start, p);
    else {
      end = p;
      endName = null;
    }
    if (mode === "results") editing = true; // la demande change : retour au formulaire, propositions gardées
  }

  function reset() {
    vias = [];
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

  function step(by: number) {
    if (!proposals.length) return;
    selectedId = proposals[(selectedIndex + by + proposals.length) % proposals.length].id;
  }

  // --- génération et sondage (toutes les secondes tant que le calcul tourne) ---
  let timer: ReturnType<typeof setTimeout> | undefined;
  let polls = 0; // numéro de la génération suivie : la réponse d'une génération plus ancienne est ignorée
  let destroyed = false;

  /** Panne passagère (réseau coupé, erreur serveur) : la lecture suivante a des chances de réussir. */
  const transient = (e: unknown) => e instanceof ApiError && (e.status === 0 || e.status >= 500);
  const RETRIES = 2;

  /** `resumed` : reprise d'une génération mémorisée, oubliée sans message si le serveur ne la connaît plus. */
  async function poll(id: string, mine: number, failures = 0, resumed = false) {
    try {
      const next = await api.parcoursState(id);
      if (mine !== polls || destroyed) return;
      job = next;
      if (next.status === "running") timer = setTimeout(() => poll(id, mine), 1000);
      else selectedId = next.result?.proposals[0]?.id ?? null;
    } catch (e) {
      if (mine !== polls || destroyed) return;
      if (transient(e) && failures < RETRIES) {
        timer = setTimeout(() => poll(id, mine, failures + 1, resumed), 1000);
        return;
      }
      if (e instanceof ApiError && e.status === 404) rememberJob(null);
      if (resumed && e instanceof ApiError && e.status === 404) {
        job = null; // application relancée depuis : rien à reprendre
        return;
      }
      // génération introuvable (404) ou panne qui dure : le suivi s'arrête, les boutons reviennent
      job = null;
      error = e;
    }
  }

  /** Points d'une demande, avec les noms connus du formulaire. */
  const named = (via: LatLon[] = []): ViaPoint[] =>
    via.map(({ lat, lon }) => ({ lat, lon, name: [...vias, ...lastVias].find((v) => v.lat === lat && v.lon === lon)?.name ?? null }));

  /** Même demande, à la distance qu'il faut pour passer par tous les points. */
  function retryAt(km: number) {
    if (!lastRequest) return;
    distance = km;
    void generate({ ...lastRequest, distance_km: km });
  }

  async function generate(req: RouteRequest) {
    const mine = ++polls;
    clearTimeout(timer);
    error = null;
    job = null;
    selectedId = null;
    cacheNote = "";
    editing = false;
    pathsOn = false;
    paths = null;
    lastRequest = req;
    lastVias = named(req.via);
    mapMenu = null;
    starting = true;
    try {
      const { id } = await api.parcoursStart(req);
      rememberJob(id);
      if (mine !== polls || destroyed) return;
      await poll(id, mine); // « starting » reste vrai jusqu'à la première réponse : la progression reste affichée
    } catch (e) {
      if (mine === polls && !destroyed) error = e;
    } finally {
      if (mine === polls) starting = false;
    }
  }

  async function clearCache() {
    menuOpen = false;
    cacheNote = "";
    error = null;
    try {
      await api.parcoursClearCache();
      cacheNote = "Cache des zones vidé";
    } catch (e) {
      error = e;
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
    const id = savedJob();
    if (id) {
      lastRequest = savedRequest();
      lastVias = named(lastRequest?.via);
      void poll(id, ++polls, 0, true);
    }
  });

  onDestroy(() => {
    destroyed = true;
    clearTimeout(timer);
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
          <button type="button" class="small ghost" onclick={clearCache} disabled={running}>Vider le cache des zones</button>
        </div>
      {/if}
    </div>
  </div>
</header>

<div class="wrap">
<div class="workspace">
  <section class="panel" aria-label="Réglages et propositions">
    {#if errorText}<p class="notice error" role="alert">{errorText}</p>{/if}

    {#if mode === "form" && editing && proposals.length}
      <button type="button" class="ghost back" onclick={() => (editing = false)}>
        <Icon name="prev" />Revenir aux {proposals.length} propositions
      </button>
    {/if}

    <div class="form-wrap" hidden={mode !== "form"}>
      <RouteForm
        bind:kind
        bind:distance
        bind:elevation
        bind:dPlus
        bind:direction
        {vias}
        {start}
        end={shownEnd}
        {startName}
        endName={kind === "a_to_b" ? endName : null}
        busy={running}
        onpick={pick}
        onstart={(p) => setStart(p)}
        onaddvia={addVia}
        onremovevia={(i) => (vias = vias.filter((_, n) => n !== i))}
        onreset={reset}
        ongenerate={generate}
      />
    </div>

    {#if mode === "running"}
      <div class="pane">
        {#if summary}
          <div class="request">
            <span class="what"><strong>{summary.title}</strong><span>{summary.detail}</span></span>
          </div>
        {/if}
        <div class="progress" role="status">
          <h2>{stepIndex < 0 ? "Préparation…" : "Génération en cours"}</h2>
          <ol class="steps-list">
            {#each STEPS as s, i (s.key)}
              {@const st = i < stepIndex ? "done" : i === stepIndex ? "now" : "todo"}
              <li class={st}>
                <span class="mark" aria-hidden="true">
                  {#if st === "done"}<Icon name="check" size={16} />{:else if st === "now"}<span class="spin"></span>{/if}
                </span>
                <span class="label">
                  <strong>{st === "done" ? s.done : st === "now" ? STAGES[s.key] : s.todo}</strong>
                  {#if st === "now" && job?.detail}<span class="meta">{job.detail}</span>{/if}
                </span>
              </li>
            {/each}
          </ol>
        </div>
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
          {#if lastRequest && job?.result?.min_distance_km}
            {@const km = job.result.min_distance_km}
            <button type="button" class="primary retry" onclick={() => retryAt(km)}>
              Passer à {km.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} km
            </button>
          {/if}
        {/if}
      </div>
    {/if}
  </section>

  <div class="mapcol">
    <div class="map" bind:this={mapEl}>
      <RouteMap {start} end={shownEnd} {proposals} selected={selectedId} {zone} vias={shown.vias} {sector}
        onpick={clickMap} onmove={() => (mapMenu = null)} onselect={(id) => (selectedId = id)}
        cursorM={hoverKm === null ? null : profileKmToM(hoverKm, profileTotalKm, geometryM)}
        onhover={(m) => hoverAt(m === null ? null : mToProfileKm(m, geometryM, profileTotalKm))} ways={shownWays} />
      {#if pathsAvailable}
        <div class="paths-ctl">
          <button type="button" class="paths-toggle" class:on={pathsOn} aria-pressed={pathsOn} onclick={togglePaths}>Chemins</button>
          {#if shownWays}<PathsLegend />{/if}
        </div>
      {/if}
      {#if mapMenu}
        <div bind:this={mapMenuEl}>
          {#key mapMenu}
            <MapMenu x={mapMenu.x} y={mapMenu.y} title={menuTitle} items={menuItems} onselect={choose} onclose={closeMapMenu} />
          {/key}
        </div>
      {/if}
      {#if mode === "form"}
        <p class="map-hint"><Icon name="pointer" size={16} />{hint}</p>
      {:else if mode === "running"}
        <div class="map-progress" aria-hidden="true">
          <span>Étape {Math.max(stepIndex, 0) + 1} sur {STEPS.length}</span>
          <span class="bar"><span style:width="{((Math.max(stepIndex, 0) + 0.5) / STEPS.length) * 100}%"></span></span>
        </div>
      {/if}
    </div>

    {#if selected && job}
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
              <button type="button" class="square" aria-label="Proposition précédente" onclick={() => step(-1)}><Icon name="prev" /></button>
              <button type="button" class="square" aria-label="Proposition suivante" onclick={() => step(1)}><Icon name="next" /></button>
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
    display: grid; grid-template-columns: minmax(290px, 360px) minmax(0, 1fr); height: max(600px, calc(100vh - 150px));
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

  .progress { display: flex; flex-direction: column; gap: 14px; }
  .progress h2 { font-size: 18px; font-weight: 800; }
  .steps-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
  .steps-list li { display: flex; gap: 14px; position: relative; padding-bottom: 18px; }
  .steps-list li:last-child { padding-bottom: 0; }
  .steps-list li:not(:last-child)::before {
    content: ""; position: absolute; left: 13px; top: 30px; bottom: 2px; width: 2px; background: var(--border);
  }
  .steps-list li.done:not(:last-child)::before { background: var(--accent); }
  .mark {
    width: 28px; height: 28px; border-radius: 50%; flex: none; display: grid; place-items: center; box-sizing: border-box;
    border: 2px solid var(--border);
  }
  .done .mark { background: var(--accent); border-color: var(--accent); color: var(--accent-text); }
  .now .mark { border-color: var(--accent); }
  .spin {
    width: 14px; height: 14px; border-radius: 50%; box-sizing: border-box;
    border: 2px solid var(--accent); border-right-color: transparent; animation: spin 0.9s linear infinite;
  }
  @media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
  .label { display: flex; flex-direction: column; padding-top: 3px; }
  .todo .label strong { color: var(--muted); font-weight: 600; }

  .list-head { display: flex; justify-content: space-between; align-items: baseline; }
  .list-head h2 { font-size: 18px; font-weight: 800; }
  .cards { display: flex; flex-direction: column; gap: 8px; }
  .retry { align-self: flex-start; }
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
