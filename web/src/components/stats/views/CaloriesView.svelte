<script lang="ts">
  import GroupChart from "../GroupChart.svelte";
  import Insight from "../Insight.svelte";
  import KpiRow from "../KpiRow.svelte";
  import type { StatActivity } from "../../../lib/api";
  import type { Period } from "../../../lib/stats/filter";
  import { fmtDay, fmtMinutes, fmtNumber } from "../../../lib/stats/format";
  import {
    bestBucketText,
    calorieKpis,
    caloriesBySport,
    caloriesPerHour,
    MIN_SESSIONS_PER_HOUR,
    missingCalories,
    perHourText,
    shareLabel,
    topSessions,
  } from "../../../lib/stats/calories";
  import { GROUP_LABEL, GROUP_VAR, groupOf, groupSeries } from "../../../lib/stats/sports";

  let {
    current,
    previous,
    period,
    onpick,
  }: {
    /** Activités de la période et du sport choisis. */
    current: StatActivity[];
    previous: StatActivity[] | null;
    period: Period;
    onpick: (p: Period) => void;
  } = $props();

  const META = {
    total: { label: "Calories actives", unit: "kcal", decimals: 0 },
    per_day: { label: "Moyenne par jour", unit: "kcal", decimals: 0 },
    per_session: { label: "Moyenne par séance", unit: "kcal", decimals: 0 },
    per_hour: { label: "Dépense par heure", unit: "kcal/h", decimals: 0 },
  };
  const EMPTY = "Pas assez de données sur cette période";

  const kpis = $derived(calorieKpis(current, previous, period).map((k) => ({ ...k, value: k.value === null ? null : Math.round(k.value) })));
  const series = $derived(groupSeries(current, period, (a) => a.active_calories ?? 0));
  const bySport = $derived(caloriesBySport(current));
  const perHour = $derived(caloriesPerHour(current));
  const maxPerHour = $derived(Math.max(0, ...perHour.map((r) => r.perHour)));
  const top = $derived(topSessions(current, 5));
  const missing = $derived(missingCalories(current));

</script>

<section aria-labelledby="cal-kpi-title">
  <h2 id="cal-kpi-title" class="sr-only">Chiffres clés des calories</h2>
  <KpiRow {kpis} meta={META} />
</section>

<section class="card stack" aria-labelledby="cal-volume-title">
  <h2 id="cal-volume-title">Calories actives par {series.bucket === "week" ? "semaine" : "mois"}</h2>
  <GroupChart data={series} unit="kcal" label="Calories actives" {onpick} />
  <Insight text={bestBucketText(series)} />
</section>

<div class="grid">
  <section class="card stack" aria-labelledby="cal-sport-title">
    <h2 id="cal-sport-title">Calories par sport</h2>
    {#if bySport.length > 0}
      <ul class="bars">
        {#each bySport as r (r.group)}
          <li>
            <span class="name">{GROUP_LABEL[r.group]}</span>
            <span class="track" aria-hidden="true"><span style:width="{(r.kcal / bySport[0].kcal) * 100}%" style:background="var({GROUP_VAR[r.group]})"></span></span>
            <span class="value">{fmtNumber(Math.round(r.kcal))} kcal · {shareLabel(r.share)}</span>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="empty">{EMPTY}</p>
    {/if}
  </section>

  <section class="card stack" aria-labelledby="cal-hour-title">
    <div><h2 id="cal-hour-title">Dépense par heure, selon le sport</h2><p class="meta">Sports avec au moins {MIN_SESSIONS_PER_HOUR} séances</p></div>
    {#if perHour.length > 0}
      <ul class="bars">
        {#each perHour as r (r.group)}
          <li>
            <span class="name">{GROUP_LABEL[r.group]}</span>
            <span class="track" aria-hidden="true"><span style:width="{(r.perHour / maxPerHour) * 100}%" style:background="var({GROUP_VAR[r.group]})"></span></span>
            <span class="value">{fmtNumber(Math.round(r.perHour))} kcal/h</span>
          </li>
        {/each}
      </ul>
      <Insight text={perHourText(perHour)} />
    {:else}
      <p class="empty">{EMPTY}</p>
    {/if}
  </section>
</div>

<section class="card stack" aria-labelledby="cal-top-title">
  <h2 id="cal-top-title">Séances les plus énergivores</h2>
  {#if top.length > 0}
    <ol class="top" aria-labelledby="cal-top-title">
      {#each top as a, i (a.id)}
        {@const g = groupOf(a)}
        <li>
          <span class="rank">{i + 1}</span>
          <span class="what">
            <span class="strong">{a.name ?? GROUP_LABEL[g]}</span>
            <span class="meta"><span class="dot" style:background="var({GROUP_VAR[g]})"></span>{GROUP_LABEL[g]} · {fmtDay(a.date)}{a.duration_s ? ` · ${fmtMinutes(Math.round(a.duration_s / 60))}` : ""}</span>
          </span>
          <span class="kcal">{fmtNumber(Math.round(a.active_calories ?? 0))} kcal</span>
        </li>
      {/each}
    </ol>
  {:else}
    <p class="empty">{EMPTY}</p>
  {/if}
</section>

<p class="meta">
  Calories actives : calories Garmin moins le métabolisme de base pendant la séance. Ce sont des estimations de la montre.
  {#if missing > 0}{missing} séance{missing > 1 ? "s" : ""} sans calories {missing > 1 ? "ne sont pas comptées" : "n'est pas comptée"}.{/if}
</p>

<style>
  .grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; }
  @media (min-width: 900px) {
    .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 20px; }
  }
  .grid > section { min-width: 0; }
  .bars { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; font-size: 13.5px; }
  .bars li { display: grid; grid-template-columns: 7rem minmax(0, 1fr) auto; align-items: center; gap: 12px; }
  .name { font-weight: 600; }
  .track { height: 10px; border-radius: 5px; background: var(--sunken); overflow: hidden; }
  .track span { display: block; height: 100%; border-radius: 5px; }
  .value { color: var(--text-2); font-variant-numeric: tabular-nums; }
  .top { list-style: none; margin: 0; padding: 0; }
  .top li { display: grid; grid-template-columns: 1.75rem minmax(0, 1fr) auto; gap: 10px; align-items: center; padding: 10px 0; border-top: 1px solid var(--divider); }
  .top li:first-child { border-top: none; }
  .rank { font-family: var(--font-display); font-weight: 800; color: var(--muted); }
  .what { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .strong { font-weight: 600; }
  .kcal { font-family: var(--font-display); font-weight: 800; font-variant-numeric: tabular-nums; }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; }
</style>
