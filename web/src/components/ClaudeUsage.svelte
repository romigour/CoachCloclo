<script lang="ts">
  import { onMount } from "svelte";
  import { api, type LlmUsageRow, type LlmUsageView } from "../lib/api";

  let view = $state<LlmUsageView | null>(null);
  let failed = $state(false);

  const EUR = new Intl.NumberFormat("fr-FR", {
    style: "currency",
    currency: "EUR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const WHEN = new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const INT = new Intl.NumberFormat("fr-FR");
  const KIND_LABELS: Record<LlmUsageRow["kind"], string> = {
    generation: "Génération de plan",
    adjustment: "Ajustement",
    race_advice: "Conseils du jour J",
  };

  function eur(v: number | null): string {
    if (v === null) return "coût inconnu";
    return v > 0 && v < 0.005 ? `< ${EUR.format(0.01)}` : `≈ ${EUR.format(v)}`;
  }

  /** Total du mois ; les actions au coût inconnu n'y sont pas, on le dit plutôt que d'annoncer un total faux. */
  function monthCost(m: LlmUsageView["month"]): string {
    if (!m.unpriced) return eur(m.cost_eur);
    if (m.cost_eur === 0) return eur(null);
    return `${eur(m.cost_eur)} (${plural(m.unpriced, "action")} sans coût connu en plus)`;
  }

  function plural(n: number, word: string): string {
    return `${n} ${word}${n > 1 ? "s" : ""}`;
  }

  function detail(r: LlmUsageRow): string {
    const parts = [
      `${INT.format(r.input_tokens)} tokens en entrée`,
      `${INT.format(r.output_tokens)} en sortie`,
      `${Math.round(r.duration_ms / 1000)} s`,
    ];
    if (r.model) parts.push(r.model);
    return parts.join(" · ");
  }

  onMount(async () => {
    try {
      const got = await api.llmUsage();
      if (!Array.isArray(got?.recent) || !got.month) throw new Error("réponse inattendue");
      view = got;
    } catch {
      failed = true;
    }
  });
</script>

<div class="set-row">
  <div class="set-label">
    <h3>Consommation Claude</h3>
    {#if failed}
      <p class="empty">Consommation indisponible pour le moment</p>
    {:else if view}
      {#if view.recent.length === 0}
        <p class="empty">Aucune génération enregistrée pour l'instant</p>
      {:else}
        <p>
          Ce mois-ci : {plural(view.month.generations, "génération")} · {plural(view.month.adjustments, "ajustement")}
          · {monthCost(view.month)}
        </p>
        {#if view.avg_generation_eur !== null}
          <p>Coût moyen d'une génération de plan : {eur(view.avg_generation_eur)}</p>
        {/if}
      {/if}
      <p class="meta">Estimation équivalent API, convertie à ≈ 0,92 €/$. En abonnement, ce n'est pas ce que tu paies.</p>
    {/if}
  </div>
  {#if view && view.recent.length > 0}
    <details class="set-extra usage">
      <summary>Dernières actions</summary>
      <ul class="usage-list">
        {#each view.recent as r (r.created_at + r.kind + r.attempts)}
          <li>
            <details>
              <summary>
                <span class="meta">{WHEN.format(new Date(r.created_at))}</span>
                <span>{KIND_LABELS[r.kind]}</span>
                <span class="cost">{eur(r.cost_eur)}</span>
                {#if r.attempts > 1}<span class="pill">{r.attempts} essais</span>{/if}
                {#if r.status === "failed"}<span class="pill">échec</span>{/if}
              </summary>
              <p class="meta">{detail(r)}</p>
            </details>
          </li>
        {/each}
      </ul>
    </details>
  {/if}
</div>

<style>
  .usage > summary { font-weight: 600; color: var(--text-2); }
  .usage-list { list-style: none; margin: 10px 0 0; padding: 0; display: grid; gap: 6px; }
  .usage-list summary { cursor: pointer; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; }
  .usage-list details p { margin: 4px 0 0; }
  .cost { margin-left: auto; font-variant-numeric: tabular-nums; }
</style>
