<script lang="ts">
  import GroupChart from "../GroupChart.svelte";
  import Insight from "../Insight.svelte";
  import KpiRow from "../KpiRow.svelte";
  import type { StatActivity } from "../../../lib/api";
  import type { Period } from "../../../lib/stats/filter";
  import { fmtDay, fmtMinutes, fmtNumber } from "../../../lib/stats/format";
  import type { Split } from "../../../lib/stats/intensity";
  import { themeColors } from "../../../lib/stats/echarts";
  import {
    crossfitIntensity,
    crossfitShareText,
    DAY_SHORT,
    GROUP_LABEL,
    GROUP_VAR,
    groupSeries,
    intensityText,
    kindOf,
    recentSessions,
    sportKpis,
    sportSplit,
    weekdayCounts,
    weekdayText,
  } from "../../../lib/stats/sports";

  let {
    acts,
    previous,
    period,
    onpick,
  }: {
    /** Autres sports que la course, sur la période. */
    acts: StatActivity[];
    previous: StatActivity[] | null;
    period: Period;
    onpick: (p: Period) => void;
  } = $props();

  const META = {
    crossfit: { label: "Séances de crossfit", unit: "", decimals: 0 },
    hours: { label: "Heures hors course", unit: "h", decimals: 1 },
    per_week: { label: "Séances par semaine", unit: "", decimals: 1 },
    crossfit_hr: { label: "FC moyenne crossfit", unit: "bpm", decimals: 0 },
  };
  const LEVELS: { key: keyof Split; label: string; zones: string }[] = [
    { key: "easy", label: "Facile", zones: "Z1-2" },
    { key: "moderate", label: "Moyen", zones: "Z3" },
    { key: "hard", label: "Dur", zones: "Z4-5" },
  ];
  const EMPTY = "Pas assez de données sur cette période";

  const kpis = $derived(sportKpis(acts, previous, period));
  const series = $derived(groupSeries(acts, period, (a) => (a.duration_s ?? 0) / 3600));
  const rows = $derived(sportSplit(acts));
  const maxHours = $derived(Math.max(0, ...rows.map((r) => r.hours)));
  const intensity = $derived(crossfitIntensity(acts));
  const days = $derived(weekdayCounts(acts));
  const maxDay = $derived(Math.max(0, ...days));
  const recent = $derived(recentSessions(acts, 8));
  const colors = $derived.by(() => {
    const z = themeColors().zones;
    return { easy: z[1], moderate: z[2], hard: z[4] };
  });
  const pct = (v: number) => Math.round(v * 100);
  /** Intensité de la case du jour : 0 (aucune séance) à 4 (le jour le plus chargé). */
  const level = (n: number) => (n === 0 || maxDay === 0 ? 0 : Math.ceil((n / maxDay) * 4));
</script>

<section aria-labelledby="sports-kpi-title">
  <h2 id="sports-kpi-title" class="sr-only">Chiffres clés hors course</h2>
  <KpiRow {kpis} meta={META} />
</section>

<section class="card stack" aria-labelledby="sports-volume-title">
  <div><h2 id="sports-volume-title">Heures par {series.bucket === "week" ? "semaine" : "mois"}</h2><p class="meta">Tout sauf la course et le trail</p></div>
  <GroupChart data={series} unit="h" decimals={1} label="Heures" {onpick} />
</section>

<div class="grid">
  <section class="card stack" aria-labelledby="sports-split-title">
    <h2 id="sports-split-title">Répartition par sport</h2>
    {#if rows.length > 0}
      <ul class="bars">
        {#each rows as r (r.kind)}
          <li>
            <span class="name">{GROUP_LABEL[r.kind]}</span>
            <span class="track" aria-hidden="true"><span style:width="{(r.hours / maxHours) * 100}%" style:background="var({GROUP_VAR[r.kind]})"></span></span>
            <span class="value">{fmtNumber(r.hours, 1)} h · {r.sessions} séance{r.sessions > 1 ? "s" : ""}</span>
          </li>
        {/each}
      </ul>
      <Insight text={crossfitShareText(rows)} />
    {:else}
      <p class="empty">{EMPTY}</p>
    {/if}
  </section>

  <section class="card stack" aria-labelledby="sports-intensity-title">
    <div><h2 id="sports-intensity-title">Intensité du crossfit</h2><p class="meta">Zones de la montre (Garmin)</p></div>
    {#if intensity.sessions === 0}
      <p class="empty">Aucune séance de crossfit sur cette période</p>
    {:else}
      {#if intensity.split}
        {@const s = intensity.split}
        <div class="split" aria-hidden="true">
          {#each LEVELS as l (l.key)}<span style:width="{s[l.key] * 100}%" style:background={colors[l.key]}></span>{/each}
        </div>
        <ul class="levels" aria-label="Facile, moyen, dur">
          {#each LEVELS as l (l.key)}
            <li><span class="swatch" style:background={colors[l.key]}></span>{l.label} <span class="meta">({l.zones})</span> <strong>{pct(s[l.key])} %</strong></li>
          {/each}
        </ul>
      {/if}
      <div class="figures">
        <div><span class="meta">FC moyenne</span><strong>{intensity.avgHr === null ? "—" : `${Math.round(intensity.avgHr)} bpm`}</strong></div>
        <div><span class="meta">FC max moyenne</span><strong>{intensity.maxHr === null ? "—" : `${Math.round(intensity.maxHr)} bpm`}</strong></div>
      </div>
      <Insight text={intensityText(intensity.split)} />
    {/if}
  </section>
</div>

<section class="card stack" aria-labelledby="sports-days-title">
  <h2 id="sports-days-title">Jours d'entraînement</h2>
  <ol class="days">
    {#each days as n, i (i)}
      <li class="l{level(n)}" aria-label="{DAY_SHORT[i]} : {n} séance{n > 1 ? 's' : ''}"><strong>{n}</strong><span>{DAY_SHORT[i]}</span></li>
    {/each}
  </ol>
  <Insight text={weekdayText(days)} />
</section>

<section class="card stack" aria-labelledby="sports-recent-title">
  <h2 id="sports-recent-title">Dernières séances</h2>
  {#if recent.length > 0}
    <div class="scroll">
      <table aria-labelledby="sports-recent-title">
        <thead><tr><th>Date</th><th>Séance</th><th>Sport</th><th class="num">Durée</th><th class="num">FC moy.</th><th class="num">kcal</th></tr></thead>
        <tbody>
          {#each recent as a (a.id)}
            {@const kind = kindOf(a) ?? "other"}
            <tr>
              <td>{fmtDay(a.date)}</td>
              <td class="strong">{a.name ?? GROUP_LABEL[kind]}</td>
              <td><span class="dot" style:background="var({GROUP_VAR[kind]})"></span>{GROUP_LABEL[kind]}</td>
              <td class="num">{a.duration_s ? fmtMinutes(Math.round(a.duration_s / 60)) : "—"}</td>
              <td class="num">{a.avg_hr === null ? "—" : Math.round(a.avg_hr)}</td>
              <td class="num">{a.active_calories === null ? "—" : fmtNumber(Math.round(a.active_calories))}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <p class="empty">{EMPTY}</p>
  {/if}
</section>

<p class="meta">Crossfit : séances Garmin « Cardio en salle » ou « HIIT », et toute séance dont le nom contient crossfit ou WOD.</p>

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
  .split { display: flex; height: 22px; border-radius: 8px; overflow: hidden; background: var(--sunken); }
  .levels { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px 20px; font-size: 13.5px; }
  .swatch { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; }
  .figures { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .figures div { display: flex; flex-direction: column; gap: 2px; background: var(--sunken); border-radius: 12px; padding: 10px 12px; }
  .figures strong { font-family: var(--font-display); font-size: 20px; font-weight: 800; font-variant-numeric: tabular-nums; }
  .days { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 8px; }
  .days li { display: flex; flex-direction: column; align-items: center; gap: 4px; font-size: 12px; color: var(--muted); }
  .days strong {
    display: flex; align-items: center; justify-content: center; width: 100%; height: 44px;
    border-radius: 10px; background: var(--sunken); color: var(--text); font-size: 15px;
  }
  .days .l1 strong { background: color-mix(in srgb, var(--sport-crossfit) 18%, var(--surface)); }
  .days .l2 strong { background: color-mix(in srgb, var(--sport-crossfit) 38%, var(--surface)); }
  .days .l3 strong { background: color-mix(in srgb, var(--sport-crossfit) 55%, var(--surface)); }
  .days .l4 strong { background: var(--sport-crossfit); color: var(--accent-text); }
  .scroll { overflow-x: auto; }
  table { width: 100%; min-width: 560px; border-collapse: collapse; font-size: 13.5px; }
  th { text-align: left; color: var(--muted); font-size: 12px; font-weight: 600; padding: 6px 8px; }
  td { padding: 8px; border-top: 1px solid var(--divider); }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  .strong { font-weight: 600; }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; }
</style>
