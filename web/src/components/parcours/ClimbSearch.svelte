<script lang="ts">
  // Où chercher des côtes : un centre (le départ, sauf choix contraire) et un rayon.
  import { tick } from "svelte";
  import type { LatLon } from "../../lib/api";
  import { RADIUS_MAX_KM, RADIUS_MIN_KM } from "../../lib/climbs";
  import { fmtPoint } from "../../lib/parcours";
  import Icon from "../Icon.svelte";
  import PlaceSearch from "./PlaceSearch.svelte";

  let {
    center,
    centerName,
    radius = $bindable(),
    dirty,
    busy,
    oncenter,
    onreset,
    onsearch,
  }: {
    center: LatLon | null;
    /** « Ton départ » ou nom du lieu ; nul pour un point placé sur la carte. */
    centerName: string | null;
    radius: number;
    /** Centre ou rayon différent de la dernière recherche. */
    dirty: boolean;
    busy: boolean;
    oncenter: (p: LatLon, name: string) => void;
    /** Revenir au départ ; absent quand il est déjà le centre. */
    onreset?: () => void;
    onsearch: () => void;
  } = $props();

  let changing = $state(false);
  let changeButton = $state<HTMLButtonElement>();

  async function close() {
    changing = false;
    await tick();
    changeButton?.focus();
  }
  function choose(p: LatLon, name: string) {
    oncenter(p, name);
    void close();
  }
  function keys(e: KeyboardEvent) {
    if (e.key !== "Escape" || !center) return;
    e.preventDefault();
    void close();
  }
</script>

<div class="climb-search">
  <div class="sub" role="group" aria-labelledby="parcours-center">
    <span class="field-label" id="parcours-center">Autour de</span>
    {#if center}
      <div class="point">
        <Icon name="pin" />
        <span class="what">
          <strong>{centerName ?? "Point placé sur la carte"}</strong>
          {#if !centerName}<span>{fmtPoint(center)}</span>{/if}
        </span>
      </div>
      <div class="tools">
        <button type="button" class="small ghost" aria-expanded={changing} disabled={busy} bind:this={changeButton} onclick={() => (changing = !changing)}>
          Changer le centre
        </button>
        {#if onreset}<button type="button" class="small ghost" disabled={busy} onclick={onreset}>Revenir au départ</button>{/if}
      </div>
    {:else}
      <p class="meta">Clique sur la carte ou cherche un lieu pour placer le centre.</p>
    {/if}
    {#if !center || (changing && !busy)}
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div onkeydown={keys}>
        <PlaceSearch label="Rechercher un centre" onchoose={choose} focused={changing} />
      </div>
    {/if}
  </div>

  <div class="sub">
    <div class="radius">
      <label for="parcours-radius">Rayon</label>
      <strong aria-hidden="true">{radius} km</strong>
    </div>
    <input
      id="parcours-radius" type="range" min={RADIUS_MIN_KM} max={RADIUS_MAX_KM} step="1"
      aria-valuetext="{radius} km" disabled={busy} bind:value={radius}
    />
  </div>

  {#if dirty && !busy}
    <button type="button" class="primary go" disabled={!center} onclick={onsearch}>Chercher les côtes</button>
  {/if}
</div>

<style>
  .climb-search { display: flex; flex-direction: column; gap: 18px; }
  .sub { display: flex; flex-direction: column; gap: 8px; }
  .field-label, .radius label { font-weight: 600; }
  .point { display: flex; align-items: center; gap: 10px; padding: 10px 14px; border-radius: 12px; background: var(--accent-soft); color: var(--accent); }
  .what { min-width: 0; display: flex; flex-direction: column; line-height: 1.3; color: var(--text); }
  .what strong { overflow-wrap: anywhere; }
  .what span { font-size: 12px; color: var(--text-2); }
  .tools { display: flex; flex-wrap: wrap; gap: 4px; margin-left: -8px; }
  .tools button { border-color: transparent; color: var(--accent); }
  .radius { display: flex; align-items: baseline; justify-content: space-between; }
  .radius strong { font: 800 18px var(--font-display); }
  input[type="range"] { width: 100%; margin: 0; padding: 0; accent-color: var(--accent); }
  .go { width: 100%; min-height: 48px; font-size: 15px; }
</style>
