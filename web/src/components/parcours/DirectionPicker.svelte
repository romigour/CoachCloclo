<script lang="ts">
  // Direction d'une boucle : huit caps disposés en rose des vents, ou « Peu importe ».
  import type { Direction } from "../../lib/api";
  import { DIRECTIONS } from "../../lib/parcours";

  let { direction = $bindable(null) }: { direction?: Direction | null } = $props();

  const chosen = $derived(DIRECTIONS.find((d) => d.key === direction));
</script>

<div class="direction" role="radiogroup" aria-label="Direction">
  <div class="rose">
    {#each DIRECTIONS as d (d.key)}
      <label class={d.key} title={d.label}>
        <input type="radio" name="parcours-direction" aria-label={d.label} value={d.key} bind:group={direction} />
        <span>
          <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" style="transform: rotate({d.bearing}deg)">
            <path d="M12 20V4M6 10l6-6 6 6" />
          </svg>
        </span>
      </label>
    {/each}
    <i aria-hidden="true"></i>
  </div>
  <div class="side">
    <span class="field-label">Direction</span>
    {#if chosen}<strong aria-hidden="true">{chosen.label}</strong>{/if}
    <label class="any">
      <input type="radio" name="parcours-direction" aria-label="Peu importe" value={null} bind:group={direction} />
      <span>Peu importe</span>
    </label>
  </div>
</div>

<style>
  .direction { display: flex; align-items: center; gap: 16px; }
  .rose {
    display: grid; grid-template-columns: repeat(3, 36px); grid-template-rows: repeat(3, 36px); gap: 4px; flex: none;
    grid-template-areas: "no n ne" "o c e" "so s se";
  }
  .rose i { grid-area: c; width: 10px; height: 10px; border-radius: 50%; background: var(--accent); place-self: center; }
  .n { grid-area: n; } .ne { grid-area: ne; } .e { grid-area: e; } .se { grid-area: se; }
  .s { grid-area: s; } .so { grid-area: so; } .o { grid-area: o; } .no { grid-area: no; }
  label { position: relative; display: block; cursor: pointer; }
  input { position: absolute; inset: 0; opacity: 0; margin: 0; width: 100%; height: 100%; cursor: pointer; }
  .rose span {
    display: grid; place-items: center; width: 36px; height: 36px; box-sizing: border-box; border-radius: 10px;
    border: 1px solid var(--border); background: var(--surface); color: var(--text-2);
  }
  .rose label:hover span { background: var(--sunken); }
  .rose input:checked + span { background: var(--accent); border-color: var(--accent); color: var(--accent-text); }
  label:focus-within span { outline: 2px solid var(--accent); outline-offset: 2px; }
  svg { fill: none; stroke: currentColor; stroke-width: 2.2; stroke-linecap: round; stroke-linejoin: round; }
  .side { display: flex; flex-direction: column; gap: 6px; align-items: flex-start; }
  .field-label { font-weight: 600; }
  .side strong { color: var(--accent); line-height: 1.2; }
  .any span {
    display: grid; place-items: center; min-height: 36px; padding: 0 12px; border-radius: 999px; box-sizing: border-box;
    border: 1px solid var(--border); font-size: 13px; font-weight: 500;
  }
  .any input:checked + span { border: 1.5px solid var(--accent); background: var(--accent-soft); color: var(--accent-strong); font-weight: 600; }
</style>
