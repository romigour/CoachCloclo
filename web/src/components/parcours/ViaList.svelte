<script lang="ts">
  // « Passer par » : la côte à monter, puis les points de passage numérotés dans l'ordre de saisie.
  import { tick } from "svelte";
  import type { LatLon } from "../../lib/api";
  import { fmtGrade, fmtLength } from "../../lib/climbs";
  import { fmtPoint, VIA_MAX, type ImposedClimb, type ViaPoint } from "../../lib/parcours";
  import Icon from "../Icon.svelte";
  import PlaceSearch from "./PlaceSearch.svelte";

  let {
    vias,
    climb = null,
    onadd,
    onremove,
    onremoveclimb,
  }: {
    vias: ViaPoint[];
    /** Côte que le parcours monte en entier ; elle compte comme un point. */
    climb?: ImposedClimb | null;
    onadd: (p: LatLon, name: string) => void;
    onremove: (index: number) => void;
    onremoveclimb?: () => void;
  } = $props();

  const full = $derived(vias.length + (climb ? 1 : 0) >= VIA_MAX);

  let adding = $state(false);
  let addButton = $state<HTMLButtonElement>();

  async function close() {
    adding = false;
    await tick();
    addButton?.focus();
  }
  function choose(p: LatLon, name: string) {
    onadd(p, name);
    void close();
  }
  function keys(e: KeyboardEvent) {
    if (e.key !== "Escape") return;
    e.preventDefault();
    void close();
  }
</script>

<div class="sub">
  <div class="head">
    <span class="field-label">Passer par</span>
    {#if full}
      <span class="meta">{VIA_MAX} points au plus</span>
    {:else}
      <button type="button" class="small ghost add" aria-expanded={adding} bind:this={addButton} onclick={() => (adding = !adding)}>
        <Icon name="plus" size={15} />Ajouter
      </button>
    {/if}
  </div>
  {#if adding && !full}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div onkeydown={keys}>
      <PlaceSearch label="Rechercher un point de passage" onchoose={choose} focused />
    </div>
  {/if}
  {#if vias.length || climb}
    <ul class="plain list" aria-label="Passer par">
      {#if climb}
        <li>
          <Icon name="mountain" />
          <span class="what">
            <strong>Côte : {climb.name}</strong>
            <span>{fmtLength(climb.ref.length_m)} · {fmtGrade(climb.grade)}</span>
          </span>
          <button type="button" class="square ghost" aria-label="Retirer la côte" title="Retirer la côte" onclick={onremoveclimb}>
            <Icon name="close" size={16} />
          </button>
        </li>
      {/if}
      {#each vias as p, i (p)}
        <li>
          <Icon name="pin" />
          <span class="what">
            <strong>{i + 1} · {p.name ?? "Point placé sur la carte"}</strong>
            {#if !p.name}<span>{fmtPoint(p)}</span>{/if}
          </span>
          <button type="button" class="square ghost" aria-label="Retirer le point {i + 1}" title="Retirer le point {i + 1}" onclick={() => onremove(i)}>
            <Icon name="close" size={16} />
          </button>
        </li>
      {/each}
    </ul>
  {/if}
  <p class="meta">
    {vias.length || climb
      ? "Clique sur la carte pour en ajouter d'autres. L'ordre de passage est choisi pour toi."
      : "Clique sur la carte pour choisir un endroit où passer."}
  </p>
</div>

<style>
  .sub { display: flex; flex-direction: column; gap: 8px; }
  .head { display: flex; align-items: center; justify-content: space-between; min-height: 32px; }
  .field-label { font-weight: 600; }
  .add { border-color: transparent; color: var(--accent); padding: 0 8px; gap: 5px; }
  .list { display: flex; flex-direction: column; gap: 6px; }
  .list li { display: flex; align-items: center; gap: 10px; padding: 2px 4px 2px 14px; border-radius: 12px; background: var(--accent-soft); color: var(--accent); }
  .what { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; line-height: 1.3; color: var(--text); }
  .what strong { overflow-wrap: anywhere; }
  .what span { font-size: 12px; color: var(--text-2); }
  .list button { border-color: transparent; color: var(--accent-strong); }
</style>
