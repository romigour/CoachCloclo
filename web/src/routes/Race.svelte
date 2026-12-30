<script lang="ts">
  import { api, type Cycle, type Goal, type PlanChange, type RaceSettings, type RaceView } from "../lib/api";
  import { formatDate } from "../lib/dates";
  import { READONLY } from "../lib/mode";
  import { goalLabel } from "../lib/goals";
  import { PRIORITY_LABELS } from "../lib/labels";
  import { isDirty, settingsError, targetLabel } from "../lib/race";
  import { fmtClock, fmtDay, fmtNumber, fmtPace } from "../lib/stats/format";
  import ErrorBanner from "../components/ErrorBanner.svelte";
  import ElevationProfile from "../components/race/ElevationProfile.svelte";
  import AidStations from "../components/race/AidStations.svelte";
  import RaceGuide from "../components/race/RaceGuide.svelte";
  import CoachAdvice from "../components/race/CoachAdvice.svelte";
  import GoalEditDialog from "../components/GoalEditDialog.svelte";

  let {
    goals,
    goalId,
    cycle = null,
    onerror: report,
    onchanged,
  }: {
    /** Objectifs à venir, au choix dans le sélecteur. */
    goals: Goal[];
    /** Objectif affiché d'abord (le prochain par défaut). */
    goalId: number;
    /** Cycle actif : un objectif au-delà de sa fin (horizon) n'a pas encore de temps estimé. */
    cycle?: Cycle | null;
    onerror?: (e: unknown) => void;
    onchanged?: () => void;
  } = $props();

  // suit `goalId` quand il change (lien Jour J d'un autre objectif), modifiable par le sélecteur
  let selectedId = $derived(goalId);
  const goal = $derived(goals.find((g) => g.id === selectedId) ?? goals[0]);
  const inHorizon = $derived(!cycle || goal.race_date > cycle.end_date);

  let editing = $state(false);

  let view = $state<RaceView | null>(null);
  let draft = $state<RaceSettings | null>(null);
  let error = $state<unknown>(null);
  let busy = $state<"load" | "save" | "refresh" | "export" | "reimport" | null>(null);
  // lecture seule : la copie du bureau peut manquer (jamais ouvert depuis la mise à jour), la page l'explique
  let missing = $state(false);

  const current = $derived<RaceSettings | null>(draft);
  const dirty = $derived(!!view && !!current && isDirty(view.settings, current));
  const formError = $derived(current ? settingsError(current) : null);

  const plan = $derived(view?.plan ?? null);
  const hasTarget = $derived(plan?.target_time_s != null);
  // les données Garmin ne servent qu'à l'estimation de repli et aux zones FC du trail
  const usesBasis = $derived(!hasTarget || view?.goal_type === "trail");
  const sent = $derived(!!view && view.workout_id !== null && !view.export_error);
  const stale = $derived(sent && !!view?.export_stale);

  function apply(v: RaceView | null) {
    view = v;
    draft = v ? structuredClone(v.settings) : null;
    missing = !v;
  }

  async function run(kind: NonNullable<typeof busy>, call: () => Promise<RaceView | null>) {
    const id = goal.id;
    busy = kind;
    try {
      const v = await call();
      if (goal.id !== id) return; // objectif changé pendant l'appel : sa réponse n'est plus la bonne
      apply(v);
      error = null;
    } catch (e) {
      if (goal.id !== id) return;
      error = e;
      // vue d'un autre objectif : son guide induirait en erreur et ses conseils viseraient l'objectif choisi
      if (view && view.goal_id !== goal.id) [view, draft] = [null, null];
      report?.(e);
    } finally {
      if (goal.id === id) busy = null;
    }
  }

  const load = () => run("load", () => api.racePlan(goal.id));
  const save = () => {
    if (formError || !current) return;
    return run("save", () => api.saveRacePlan(goal.id, current));
  };
  const refresh = () => run("refresh", () => api.refreshRacePlan(goal.id));
  const reimport = () => run("reimport", () => api.reimportRacePlan(goal.id));
  const exportToWatch = () => run("export", () => api.exportRacePlan(goal.id));
  // l'erreur de Claude reste dans la section des conseils : ni bandeau ni `onerror`
  async function askAdvice() {
    const [id, keepDraft] = [goal.id, dirty];
    const v = await api.raceAdvice(id);
    if (goal.id !== id) return; // objectif changé dans le sélecteur pendant la demande
    // un brouillon en cours n'est pas perdu : seuls les conseils et le guide enregistré changent
    view = v;
    if (!keepDraft) draft = structuredClone(v.settings);
  }

  /** Indication d'un champ glucides / eau vide : la valeur recommandée quand le guide l'a utilisée. */
  function recommended(field: "carbs_g_h" | "water_ml_h"): string {
    if (!view || view.settings[field] != null) return "recommandé";
    return `recommandé : ${view.guide.nutrition[field]}`;
  }

  $effect(() => {
    goal.id;
    load();
  });

  // comme depuis la page Objectifs
  function edited(r: PlanChange) {
    editing = false;
    onchanged?.();
    if (r.proposal_id != null) location.hash = "#/proposal";
    // le bandeau « Générer » ou « Mettre à jour l'entraînement » y attend
    else if (r.needs_generation || r.adjust_due) location.hash = "#/goal";
    else load();
  }
</script>

<header class="page-head">
  <div>
    <p class="eyebrow">{fmtDay(goal.race_date)}</p>
    <h1>Jour J</h1>
  </div>
  <label class="pick">
    Objectif
    <select bind:value={selectedId}>
      {#each goals as g (g.id)}
        <option value={g.id}>{goalLabel(g)} · {formatDate(g.race_date)} ({PRIORITY_LABELS[g.priority]})</option>
      {/each}
    </select>
  </label>
</header>

<ErrorBanner {error} onpin={load} />

{#if READONLY && view?.updated_at}
  <p class="meta" role="status">Mis à jour le {formatDate(view.updated_at.slice(0, 10))}</p>
{/if}

{#if READONLY && missing && !error}
  <p class="card">Ouvre le Jour J sur l'ordinateur pour préparer ce guide.</p>
{/if}

{#if view && draft && plan}
  <RaceGuide {view} horizon={inHorizon}>
    {#snippet settings()}
      {#if !READONLY}
      <section class="card lg stack" aria-label="Réglages">
        <h2>Réglages</h2>
        <div class="head-grid">
          <div>
            <label for="race-start">Heure de départ</label>
            <input id="race-start" type="time" bind:value={draft!.start_time} />
          </div>
          <div>
            <p class="meta">Temps visé, date, distance</p>
            <button type="button" onclick={() => (editing = true)}>Modifier l'objectif</button>
          </div>
          {#if usesBasis}
            <div>
              <p class="meta">Données Garmin du {fmtDay(view!.basis_date)}</p>
              <button type="button" onclick={refresh} disabled={busy !== null || dirty}>Actualiser</button>
            </div>
          {/if}
          <div>
            <label for="race-carbs">Glucides (g/h)</label>
            <input id="race-carbs" type="number" min="0" placeholder={recommended("carbs_g_h")} bind:value={draft!.carbs_g_h} />
          </div>
          <div>
            <label for="race-water">Eau (ml/h)</label>
            <input id="race-water" type="number" min="0" placeholder={recommended("water_ml_h")} bind:value={draft!.water_ml_h} />
          </div>
          {#if view!.goal_type === "trail"}
            <div>
              <label for="race-carry">Contenance emportée (ml)</label>
              <input id="race-carry" type="number" min="0" bind:value={draft!.carry_ml} />
            </div>
          {/if}
        </div>
        <p class="meta">Laisse glucides et eau vides pour suivre la recommandation selon la durée prévue.</p>
      </section>
      {/if}
    {/snippet}
  </RaceGuide>

  <!-- recréé à chaque objectif : l'erreur ou l'attente d'un autre objectif ne le suit pas -->
  {#key goal.id}
    <CoachAdvice {view} disabled={busy !== null} onask={READONLY ? undefined : askAdvice} />
  {/key}

  {#if view.profile || view.goal_type === "trail"}
    <details class="card lg course">
      <summary><h2>Parcours</h2></summary>
      <div class="stack">
        {#if view.profile}
          <ElevationProfile profile={view.profile} segments={plan.segments} stations={view.goal_type === "trail" ? draft.aid_stations : []} />
        {/if}
        <div class="scroll">
          <table aria-label="Segments">
            <thead>
              <tr>
                <th>N°</th><th>Type</th><th>Km</th><th>D+ / D-</th><th>Pente</th><th>Allure</th>
                <th>Temps</th><th>Cumulé</th><th>Heure</th><th>Cible montre</th>
              </tr>
            </thead>
            <tbody>
              {#each plan.segments as s (s.index)}
                <tr>
                  <td>{s.index}</td>
                  <td>{s.kind}</td>
                  <td>{fmtNumber(s.start_km, 1)} → {fmtNumber(s.end_km, 1)}</td>
                  <td>+{s.d_plus_m} / -{s.d_minus_m} m</td>
                  <td>{fmtNumber(s.avg_grade_pct, 1)} %</td>
                  <td>{s.pace_s_km ? fmtPace(s.pace_s_km) : "—"}</td>
                  <td>{s.time_s ? fmtClock(s.time_s) : "—"}</td>
                  <td>{s.elapsed_s ? fmtClock(s.elapsed_s) : "—"}</td>
                  <td>{s.clock ?? "—"}</td>
                  <td>{targetLabel(s)}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      </div>
    </details>
  {/if}

  {#if view.goal_type === "trail" && !READONLY}
    <section class="card lg stack">
      <h2>Ravitaillements</h2>
      <AidStations
        stations={draft.aid_stations}
        distanceKm={plan.distance_km}
        passages={plan.aid_passages}
        canReimport={busy === null && !dirty}
        onchange={(s) => (draft!.aid_stations = s)}
        onreimport={reimport}
      />
    </section>
  {/if}

  {#if !READONLY}
  <div class="row actions">
    {#if formError}<span class="error" role="alert">{formError}</span>{/if}
    {#if dirty}<span class="meta" role="status">Modifications non enregistrées</span>{/if}
    <button type="button" class="primary" onclick={save} disabled={busy !== null || !dirty || !!formError}>Enregistrer</button>
    <button type="button" onclick={exportToWatch} disabled={busy !== null || dirty}>Envoyer à la montre</button>
    {#if stale}
      <span class="meta" role="status">Plan modifié depuis l'envoi : renvoie-le à la montre</span>
    {:else if sent}
      <span class="meta" role="status">Envoyé à la montre</span>
    {/if}
    {#if view.export_error}<span class="error" role="alert">Échec de l'envoi : {view.export_error}</span>{/if}
  </div>
  {/if}
{/if}

{#if editing}
  <GoalEditDialog {goal} onclose={() => (editing = false)} onsaved={edited} />
{/if}

<style>
  .pick { display: flex; flex-direction: column; gap: 4px; min-width: 0; max-width: 100%; font-size: 13px; color: var(--muted); }
  .pick select { width: 100%; } /* un nom de course long ne dépasse pas de l'écran */
  .head-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 16px; align-items: start; }
  h2 { margin: 0; }
  .course summary { cursor: pointer; list-style: revert; }
  .course summary h2 { display: inline; }
  .course[open] summary { margin-bottom: 14px; }
  .scroll { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
  th, td { text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--divider); white-space: nowrap; }
  th { color: var(--muted); font-weight: 500; font-size: 13px; }
  .error { color: var(--danger); margin: 0; }
  .actions { align-items: center; gap: 12px; flex-wrap: wrap; }
</style>
