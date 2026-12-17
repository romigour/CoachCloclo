<script lang="ts">
  // « Passer par » : points de passage numérotés dans l'ordre de saisie.
  import { tick } from "svelte";
  import type { LatLon } from "../../lib/api";
  import { fmtPoint, VIA_MAX, type ViaPoint } from "../../lib/parcours";
  import Icon from "../Icon.svelte";
  import PlaceSearch from "./PlaceSearch.svelte";

  let {
    vias,
    onadd,
    onremove,
  }: { vias: ViaPoint[]; onadd: (p: LatLon, name: string) => void; onremove: (index: number) => void } = $props();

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
    {#if vias.length >= VIA_MAX}
      <span class="meta">{VIA_MAX} points au plus</span>
    {:else}
      <button type="button" class="small ghost add" aria-expanded={adding} bind:this={addButton} onclick={() => (adding = !adding)}>
        <Icon name="plus" size={15} />Ajouter
      </button>
    {/if}
  </div>
  {#if adding && vias.length < VIA_MAX}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div onkeydown={keys}>
      <PlaceSearch label="Rechercher un point de passage" onchoose={choose} focused />
    </div>
  {/if}
  {#if vias.length}
    <ul class="plain list">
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
    {vias.length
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
