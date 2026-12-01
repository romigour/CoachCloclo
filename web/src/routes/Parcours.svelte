<script lang="ts">
  import { onDestroy, onMount } from "svelte";
  import { api, ApiError, type JobState, type LatLon, type RouteRequest } from "../lib/api";
  import { STAGES } from "../lib/parcours";
  import RouteForm from "../components/parcours/RouteForm.svelte";
  import RouteMap from "../components/parcours/RouteMap.svelte";
  import ProposalCard from "../components/parcours/ProposalCard.svelte";
  import ElevationProfile from "../components/race/ElevationProfile.svelte";

  const START_KEY = "parcours.start";
  /** Génération suivie, gardée le temps de l'onglet : revenir sur la page reprend le suivi. */
  const JOB_KEY = "parcours.job";

  function savedJob(): string | null {
    try {
      return sessionStorage.getItem(JOB_KEY);
    } catch {
      return null;
    }
  }

  function rememberJob(id: string | null) {
    try {
      if (id) sessionStorage.setItem(JOB_KEY, id);
      else sessionStorage.removeItem(JOB_KEY);
    } catch {
      // stockage indisponible : le suivi ne survivra pas à un changement de page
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

  let kind = $state<RouteRequest["kind"]>("loop");
  let start = $state<LatLon | null>(savedStart());
  let end = $state<LatLon | null>(null);
  let job = $state<JobState | null>(null);
  let starting = $state(false);
  let error = $state<unknown>(null);
  let selectedId = $state<string | null>(null);
  let cacheNote = $state("");

  const shownEnd = $derived(kind === "a_to_b" ? end : null);
  const running = $derived(starting || job?.status === "running");
  const proposals = $derived(job?.status === "done" ? (job.result?.proposals ?? []) : []);
  const selected = $derived(proposals.find((p) => p.id === selectedId) ?? null);
  const profile = $derived(selected ? selected.profile.map((p): [number, number] => [p.km, p.ele_m]) : null);
  const errorText = $derived.by(() => {
    if (error) return error instanceof Error ? error.message : "Erreur inattendue";
    if (job?.status === "error") return job.error ?? "La génération a échoué";
    if (job?.status === "cancelled") return "Génération annulée";
    return "";
  });

  function setStart(p: LatLon) {
    start = p;
    try {
      localStorage.setItem(START_KEY, JSON.stringify(p));
    } catch {
      // stockage indisponible (navigation privée) : le départ n'est simplement pas mémorisé
    }
  }

  /** Clic sur la carte ou lieu choisi : le départ, ou l'arrivée d'un A→B dont le départ est placé. */
  function pick(p: LatLon) {
    if (kind === "a_to_b" && start) end = p;
    else setStart(p);
  }

  function reset() {
    start = null;
    end = null;
    try {
      localStorage.removeItem(START_KEY);
    } catch {
      // rien à effacer
    }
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

  async function generate(req: RouteRequest) {
    const mine = ++polls;
    clearTimeout(timer);
    error = null;
    job = null;
    selectedId = null;
    cacheNote = "";
    starting = true;
    try {
      const { id } = await api.parcoursStart(req);
      rememberJob(id);
      if (mine !== polls || destroyed) return;
      await poll(id, mine); // « starting » reste vrai jusqu'à la première réponse : Générer reste désactivé
    } catch (e) {
      if (mine === polls && !destroyed) error = e;
    } finally {
      if (mine === polls) starting = false;
    }
  }

  async function clearCache() {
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
    const id = savedJob();
    if (id) void poll(id, ++polls, 0, true);
  });

  onDestroy(() => {
    destroyed = true;
    clearTimeout(timer);
  });
</script>

<header class="page-head">
  <div>
    <p class="eyebrow">Générateur</p>
    <h1>Parcours</h1>
  </div>
</header>

<RouteForm bind:kind {start} end={shownEnd} busy={running} onpick={pick} onstart={setStart} onreset={reset} ongenerate={generate} />

{#if errorText}<p class="card notice error" role="alert">{errorText}</p>{/if}
{#if job?.status === "running"}
  <p class="card busy" role="status">
    {job.stage ? STAGES[job.stage] : "Préparation…"}
    {#if job.detail}<span class="meta detail">{job.detail}</span>{/if}
  </p>
{:else if starting}
  <p class="card busy" role="status">Préparation…</p>
{/if}

<div class="parcours">
  <div class="list">
    {#if job?.status === "done" && !proposals.length}
      <p class="card">{job.result?.message ?? "Aucune proposition pour cette demande."}</p>
    {/if}
    {#if proposals.length}
      <div class="cards" role="group" aria-label="Propositions">
        {#each proposals as p, i (p.id)}
          <ProposalCard proposal={p} index={i} selected={p.id === selectedId} onselect={() => (selectedId = p.id)} />
        {/each}
      </div>
    {/if}
    {#if job && selected}
      <a class="button primary gpx" href={api.parcoursGpxUrl(job.id, selected.id)} download>Télécharger le GPX</a>
    {/if}
    <div class="cache">
      <button type="button" class="small ghost" onclick={clearCache} disabled={running}>Vider le cache des zones</button>
      {#if cacheNote}<span class="meta" role="status">{cacheNote}</span>{/if}
    </div>
  </div>
  <div class="mapcol">
    <div class="map card">
      <RouteMap {start} end={shownEnd} {proposals} selected={selectedId} onpick={pick} />
    </div>
    {#if selected}
      <section class="card stack">
        <h2>Profil d'altitude</h2>
        <ElevationProfile {profile} segments={[]} stations={[]} />
      </section>
    {/if}
  </div>
</div>

<style>
  .parcours { display: grid; grid-template-columns: minmax(260px, 340px) minmax(0, 1fr); gap: 20px; align-items: start; }
  .list, .mapcol { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
  .cards { display: flex; flex-direction: column; gap: 10px; }
  .map { padding: 0; overflow: hidden; height: 520px; }
  .gpx {
    align-self: flex-start; display: inline-flex; align-items: center; text-decoration: none;
    background: var(--accent); color: var(--accent-text); border-color: var(--accent); padding: 0 20px;
  }
  .gpx:hover { background: var(--accent-strong); color: var(--accent-text); }
  .cache { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .notice { padding: 12px 16px; }
  .busy .detail { display: block; margin-top: 4px; }
  @media (max-width: 767px) {
    .parcours { grid-template-columns: minmax(0, 1fr); }
    .map { height: 360px; }
  }
</style>
