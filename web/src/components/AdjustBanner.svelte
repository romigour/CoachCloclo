<script lang="ts">
  import { api, type Cycle } from "../lib/api";
  import { READONLY } from "../lib/mode";
  import ErrorBanner from "./ErrorBanner.svelte";

  let {
    cycle,
    onproposal,
  }: {
    cycle: Cycle | null;
    /** La mise à jour a produit une proposition : la page l'ouvre. */
    onproposal?: (proposalId: number) => void;
  } = $props();

  let busy = $state(false);
  let error = $state<unknown>(null);

  const done = $derived(cycle?.pending_done ?? 0);
  // objectifs changés ou séances rattachées à analyser sur un plan validé ;
  // un plan à régénérer a déjà son bandeau « Générer »
  const shown = $derived(
    !!cycle && (cycle.adjust_due || done > 0) && cycle.plan_accepted && !cycle.needs_generation,
  );
  const goals = $derived(!!cycle?.adjust_due);
  const title = $derived(
    !goals
      ? `${done} ${done > 1 ? "séances réalisées" : "séance réalisée"} à analyser`
      : done > 0
        ? `Tes objectifs ont changé et ${done} ${done > 1 ? "séances sont" : "séance est"} à analyser`
        : "Tes objectifs ont changé",
  );

  /** Une seule demande à Claude pour les changements d'objectif et les séances en attente. */
  async function update() {
    busy = true;
    error = null;
    try {
      const r = await api.requestAdjustment();
      onproposal?.(r.proposal_id);
    } catch (e) {
      error = e;
    } finally {
      busy = false;
    }
  }
</script>

{#if shown}
  <section class="card stack" aria-label="Plan à mettre à jour">
    <div class="row spread">
      <p>
        <strong>{title}</strong><br />
        <span class="meta">
          {goals
            ? "Lance la mise à jour quand tu as fini tes modifications."
            : "Lance l'analyse quand tu as fini tes rattachements."}
        </span>
      </p>
      {#if READONLY}
        <span class="meta">À faire depuis l'ordinateur</span>
      {:else}
        <button class="primary" onclick={update} disabled={busy}>
          {goals ? "Mettre à jour l'entraînement" : "Analyser avec Claude"}
        </button>
      {/if}
    </div>
    {#if busy}<p class="meta" role="status">Claude ajuste ton plan… (cela peut prendre une minute)</p>{/if}
    <ErrorBanner {error} />
  </section>
{/if}
