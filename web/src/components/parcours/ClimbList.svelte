<script lang="ts">
  // Côtes trouvées : filtres et tri (sans nouvelle recherche), puis une ligne par côte.
  import type { Climb } from "../../lib/api";
  import { climbFacts, fmtGrade, gradeColor, miniProfile, SORTS, type ClimbFilters, type ClimbSort } from "../../lib/climbs";

  let {
    climbs,
    labels,
    fallback,
    radiusKm,
    filters = $bindable(),
    sort = $bindable(),
    selected,
    onselect,
  }: {
    /** Côtes à montrer, déjà filtrées et triées. */
    climbs: Climb[];
    /** Nom affiché de chaque côte. */
    labels: Map<string, string>;
    /** Aucune côte ne répond aux filtres : celles-ci sont les plus hautes. */
    fallback: boolean;
    /** Rayon de la recherche qui a donné ces côtes. */
    radiusKm: number;
    filters: ClimbFilters;
    sort: ClimbSort;
    selected: string | null;
    onselect: (id: string) => void;
  } = $props();

  const TYPES: { key: keyof ClimbFilters; label: string; title: string }[] = [
    { key: "steep", label: "Courtes et raides", title: "150 à 400 m, 8 % et plus" },
    { key: "long", label: "Longues", title: "1 km et plus" },
    { key: "high", label: "Gros D+", title: "100 m de D+ et plus" },
    { key: "carFree", label: "Sans voiture", title: "80 % de la montée au moins sans voiture" },
  ];

  const PAGE = 50;
  /** Lignes demandées pour cette liste-ci : une autre liste repart de 50. */
  let more = $state.raw<{ of: Climb[]; count: number } | null>(null);
  const chosenAt = $derived(climbs.findIndex((c) => c.id === selected));
  /** La côte choisie (sur la carte) est toujours dans la liste. */
  const count = $derived(Math.max(more?.of === climbs ? more.count : PAGE, Math.ceil((chosenAt + 1) / PAGE) * PAGE));

  // Côte choisie sur la carte : la liste défile jusqu'à elle (pas la page, quand la carte est au-dessus).
  let rowsEl = $state<HTMLDivElement>();
  $effect(() => {
    const row = selected && rowsEl?.querySelector<HTMLElement>("[aria-pressed='true']");
    const panel = row && row.closest<HTMLElement>("section");
    if (!row || !panel || panel.scrollHeight <= panel.clientHeight) return;
    const [r, box] = [row.getBoundingClientRect(), panel.getBoundingClientRect()];
    if (r.top < box.top) panel.scrollTop += r.top - box.top - 12;
    else if (r.bottom > box.bottom) panel.scrollTop += r.bottom - box.bottom + 12;
  });

  const WIDTH = 56;
  const HEIGHT = 30;
</script>

<div class="climb-list">
  <div class="chips" role="group" aria-label="Filtres">
    {#each TYPES as t (t.key)}
      <button type="button" aria-pressed={filters[t.key]} title={t.title} onclick={() => (filters = { ...filters, [t.key]: !filters[t.key] })}>
        {t.label}
      </button>
    {/each}
  </div>

  {#if fallback}
    <p class="note" role="note">Aucune côte de ce type à {radiusKm} km ; voici les plus hautes</p>
  {:else}
    <div class="list-head">
      <h2>{climbs.length} côte{climbs.length > 1 ? "s" : ""}</h2>
      <select aria-label="Trier" bind:value={sort}>
        {#each SORTS as s (s.key)}<option value={s.key}>{s.label}</option>{/each}
      </select>
    </div>
  {/if}

  <div class="rows" role="group" aria-label="Côtes" bind:this={rowsEl}>
    {#each climbs.slice(0, count) as c (c.id)}
      {@const color = gradeColor(c.grade)}
      <button type="button" class="climb" class:selected={c.id === selected} aria-pressed={c.id === selected} onclick={() => onselect(c.id)}>
        <svg viewBox="0 0 {WIDTH} {HEIGHT}" width={WIDTH} height={HEIGHT} aria-hidden="true">
          <polygon points="0,{HEIGHT} {miniProfile(c, WIDTH, HEIGHT - 4)} {WIDTH},{HEIGHT}" fill={color} />
        </svg>
        <span class="what">
          <strong>{labels.get(c.id) ?? c.name}</strong>
          <span>{climbFacts(c)}</span>
        </span>
        <span class="grade"><span class="swatch" style:background={color} aria-hidden="true"></span>{fmtGrade(c.grade)}</span>
      </button>
    {/each}
  </div>
  {#if climbs.length > count}
    <button type="button" class="ghost" onclick={() => (more = { of: climbs, count: count + PAGE })}>Afficher plus</button>
  {/if}
</div>

<style>
  .climb-list { display: flex; flex-direction: column; gap: 14px; }
  .chips { gap: 6px; }
  .chips button { min-height: 36px; padding: 0 12px; font-size: 13px; }
  .note { padding: 12px 14px; border-radius: 12px; background: var(--sunken); }
  .list-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
  .list-head h2 { font-size: 18px; font-weight: 800; }
  .list-head select { width: auto; min-height: 36px; font-size: 13px; }
  .rows { display: flex; flex-direction: column; gap: 6px; }
  .climb {
    display: flex; align-items: center; gap: 12px; width: 100%; height: auto; min-height: 56px; padding: 8px 12px;
    text-align: left; border-radius: 12px; background: var(--surface); color: var(--text); font-weight: 400;
  }
  .climb:hover:not(:disabled) { background: var(--surface); border-color: var(--muted); }
  .climb.selected, .climb.selected:hover:not(:disabled) {
    border-color: var(--accent); box-shadow: inset 0 0 0 1px var(--accent); background: var(--accent-soft);
  }
  /* fond clair dans les deux thèmes : le brun des côtes les plus raides reste visible */
  .climb svg { flex: none; border-radius: 6px; background: #f4f1ea; }
  .what { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; line-height: 1.35; }
  .what strong { overflow-wrap: anywhere; }
  .what span { font-size: 12px; color: var(--text-2); }
  .grade { flex: none; display: inline-flex; align-items: center; gap: 6px; font-weight: 700; font-size: 14px; }
  .swatch { width: 10px; height: 10px; border-radius: 3px; box-shadow: 0 0 0 1.5px #f4f1ea; }
</style>
