<script lang="ts">
  import { onMount } from "svelte";
  import { api, type Change, type Proposal, type Session } from "../lib/api";
  import { load as cached } from "../lib/cache";
  import { addDays, defaultExportDate, formatDay, type Weekday } from "../lib/dates";
  import { formatSteps } from "../lib/steps";
  import { currentZones } from "../lib/zones.svelte";
  import ErrorBanner from "../components/ErrorBanner.svelte";
  import IntensityProfile from "../components/IntensityProfile.svelte";
  import Icon from "../components/Icon.svelte";
  import { takeNotice } from "../lib/notice";

  let { onchanged }: { onchanged?: () => void } = $props();

  let proposal = $state<Proposal | null>(null);
  type Planned = Session & { week_index: number };
  let current = $state<Map<number, Planned> | null>(null); // séances du plan (null : pas encore lues)
  let planStart = $state<string | null>(null); // lundi de la semaine 1
  let loaded = $state(false); // relue depuis le serveur : une proposition en cache ne peut pas être décidée
  let error = $state<unknown>(null);
  let busy = $state(false);
  let warning = $state("");
  // avertissement du changement d'objectif qui a créé cette proposition (bloc, courses rapprochées)
  const notice = takeNotice();

  const OP_LABEL = { modify: "Modifiée", add: "Ajoutée", remove: "Retirée" } as const;

  async function load() {
    try {
      await Promise.all([
        cached("proposal", () => api.pendingProposal(), (p) => (proposal = p)),
        cached("plan", () => api.plan(), (plan) => {
          current = new Map(
            plan.weeks.flatMap((w) => w.sessions.map((s) => [s.id, { ...s, week_index: w.week_index }] as const)),
          );
          planStart = plan.cycle?.plan_start ?? null;
        }),
      ]);
      loaded = true;
    } catch (e) {
      error = e;
    }
  }
  onMount(load);

  const before = (c: Change) => (c.session_id != null ? current?.get(c.session_id) : undefined);
  const heading = (c: Change) => {
    const b = before(c);
    if (b) return b.title;
    return c.session_id != null ? `Séance n° ${c.session_id}` : "Nouvelle séance";
  };

  /** « jeudi 19 novembre · semaine 3 » */
  function when(s: { week_index: number; suggested_day: Weekday; scheduled_date?: string | null }): string {
    const week = `semaine\u00a0${s.week_index}`;
    if (!planStart) return `${s.suggested_day} · ${week}`;
    const monday = addDays(planStart, 7 * (s.week_index - 1));
    return `${formatDay(s.scheduled_date ?? defaultExportDate(monday, s.suggested_day))} · ${week}`;
  }
  /** Date de la séance une fois le changement accepté : une séance envoyée sur la montre garde la sienne. */
  const whenAfter = (c: Change) => c.session && when({ ...c.session, scheduled_date: before(c)?.scheduled_date });

  async function decide(accept: boolean) {
    if (!proposal) return;
    busy = true;
    error = null;
    try {
      if (accept) {
        const r = await api.acceptProposal(proposal.id);
        if (r.sync_error_ids.length) {
          warning = "Certaines séances n'ont pas pu être synchronisées avec Garmin : réessaie depuis le programme.";
          proposal = null;
          onchanged?.();
          return;
        }
      } else {
        await api.rejectProposal(proposal.id);
      }
      onchanged?.();
      location.hash = "#/week";
    } catch (e) {
      error = e;
    } finally {
      busy = false;
    }
  }
</script>

<header class="page-head">
  <div>
    {#if proposal}
      <p class="eyebrow">Reçue le {new Date(proposal.created_at).toLocaleString("fr-FR", { dateStyle: "long", timeStyle: "short" })}</p>
      <h1>
        Claude propose {proposal.changes.length}
        {proposal.changes.length > 1 ? "changements" : "changement"}
      </h1>
    {:else}
      <h1>Propositions de Claude</h1>
    {/if}
  </div>
</header>

<ErrorBanner {error} onpin={load} />

{#if notice}
  <p class="card" role="status">{notice}</p>
{/if}

{#if warning}
  <p class="banner warning">{warning} <a href="#/week">Voir la semaine</a></p>
{/if}

{#if proposal && current}
  <div class="cols">
    <section class="col-side card stack" style:flex-basis="320px">
      <h2>Ce que Claude a observé</h2>
      <p>{proposal.analysis}</p>
    </section>

    <section class="col-main">
      <h2>Changements proposés</h2>
      {#each proposal.changes as c, i (i)}
        {@const b = before(c)}
        <article class="card stack change {c.op}">
          <div class="row spread">
            <span class="row tight">
              <strong>{heading(c)}</strong>
              {#if c.session?.sport === "bike" && c.op !== "remove"}
                <span class="chip"><Icon name="bike" size={14} /> Vélo</span>
              {/if}
            </span>
            <span class="pill" class:done={c.op !== "remove"} class:missed={c.op === "remove"}>{OP_LABEL[c.op]}</span>
          </div>
          <div class="diff">
            <div class="side before">
              <span class="k">AVANT</span>
              <span class="v">{c.op === "add" ? "Aucune séance" : (b?.title ?? "Séance actuelle")}</span>
              {#if b}<span class="when">{when(b)}</span>{/if}
            </div>
            <Icon name="arrow" size={20} />
            <div class="side after">
              <span class="k">APRÈS</span>
              <span class="v">{c.op === "remove" ? "Séance retirée" : (c.session?.title ?? "")}</span>
              {#if c.op !== "remove"}<span class="when">{whenAfter(c)}</span>{/if}
            </div>
          </div>
          {#if c.session && c.op !== "remove"}
            <IntensityProfile steps={c.session.steps} small />
            <ul class="steps">
              {#each formatSteps(c.session.steps, currentZones()) as line, j (j)}<li>{line}</li>{/each}
            </ul>
          {/if}
          <p class="tip">{c.reason}</p>
        </article>
      {:else}
        <p class="card empty">Aucun changement proposé.</p>
      {/each}
    </section>
  </div>

  <div class="action-bar">
    <p>En acceptant, les séances déjà envoyées sont mises à jour dans ton calendrier Garmin.</p>
    <button onclick={() => decide(false)} disabled={busy || !loaded}>Refuser</button>
    <button class="primary" onclick={() => decide(true)} disabled={busy || !loaded}>Accepter les changements</button>
  </div>
{:else if loaded && !warning}
  <p class="card">Aucune proposition en attente. Claude en propose après l'analyse de tes séances. <a href="#/week">Retour à ma semaine</a></p>
{/if}
