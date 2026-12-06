<script lang="ts">
  import Insight from "../Insight.svelte";
  import type { Shoe } from "../../../lib/api";
  import { fmtNumber } from "../../../lib/stats/format";
  import { estimateText, lifetimeMonths, shoeState, shoesInsight } from "../../../lib/stats/shoes";

  let { shoes, today }: { shoes: Shoe[]; today: string } = $props();

  const km = (m: number) => fmtNumber(Math.round(m / 1000));
  const usage = (rate: number | null, runs: number) =>
    `${rate === null ? "" : `${Math.round(rate)} km/sem. · `}${runs} sortie${runs > 1 ? "s" : ""}`;

  const active = $derived(
    shoes
      .filter((s) => s.status === "active")
      .map((shoe) => ({ shoe, state: shoeState(shoe, today) }))
      .sort((a, b) => b.state.ratio - a.state.ratio),
  );
  // Retirées : de la plus récemment utilisée à la plus ancienne.
  const retired = $derived(
    shoes
      .filter((s) => s.status === "retired")
      .map((shoe) => ({ shoe, last: shoe.activities.at(-1)?.date ?? "", months: lifetimeMonths(shoe) }))
      .sort((a, b) => b.last.localeCompare(a.last)),
  );
</script>

{#if shoes.length === 0}
  <p class="card empty">
    Associe tes chaussures à tes activités dans Garmin Connect : elles apparaîtront ici après la prochaine synchro.
  </p>
{:else}
  {#if active.length > 0}
    <section class="stack" aria-labelledby="shoes-title">
      <h2 id="shoes-title" class="sr-only">Paires actives</h2>
      <div class="pairs">
        {#each active as { shoe, state } (shoe.uuid)}
          {@const pct = Math.round(state.ratio * 100)}
          <article class="card pair" aria-label={shoe.name}>
            <h3>{shoe.name}</h3>
            <p class="figure"><strong>{km(shoe.distance_m)} / {km(state.thresholdM)} km</strong></p>
            {#if state.defaultThreshold}
              <p class="meta">seuil par défaut, à régler dans Garmin Connect</p>
            {/if}
            <div
              class="gauge"
              class:warn={state.level > 0}
              role="meter"
              aria-label="Usure"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={pct}
            >
              <i style:width="{Math.min(pct, 100)}%"></i>
            </div>
            <p class="estimate" class:warn={state.level > 0}>{estimateText(state.estimate)}</p>
            <p class="meta">{usage(state.rateKmWeek, state.runs)}</p>
          </article>
        {/each}
      </div>
      <Insight text={shoesInsight(active)} />
    </section>
  {/if}

  {#if retired.length > 0}
    <section class="card">
      <table>
        <caption>Paires retirées</caption>
        <thead><tr><th scope="col">Paire</th><th scope="col">Km</th><th scope="col">Durée</th></tr></thead>
        <tbody>
          {#each retired as { shoe, months } (shoe.uuid)}
            <tr><td>{shoe.name}</td><td>{km(shoe.distance_m)}</td><td>{months === null ? "—" : `${months} mois`}</td></tr>
          {/each}
        </tbody>
      </table>
    </section>
  {/if}
{/if}

<style>
  .pairs {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }
  @media (min-width: 700px) {
    .pairs { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  .pair { display: flex; flex-direction: column; gap: 6px; }
  h3 { margin: 0; font-size: 15px; }
  p { margin: 0; }
  .figure strong {
    font-family: var(--font-display);
    font-size: 24px;
    font-weight: 800;
    font-variant-numeric: tabular-nums;
  }
  .gauge { height: 8px; border-radius: 999px; background: var(--sunken); overflow: hidden; }
  .gauge i { display: block; height: 100%; border-radius: 999px; background: var(--accent); }
  .gauge.warn i { background: var(--hot); }
  .estimate { font-weight: 600; }
  .estimate.warn { color: var(--hot-strong); }
  table { width: 100%; border-collapse: collapse; font-size: 14px; }
  caption { text-align: left; font-weight: 700; margin-bottom: 8px; }
  th { text-align: left; color: var(--muted); font-weight: 600; }
  th, td { padding: 6px 4px; border-top: 1px solid var(--divider); font-variant-numeric: tabular-nums; }
  thead th { border-top: 0; }
</style>
