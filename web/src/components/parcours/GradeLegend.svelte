<script lang="ts">
  import { GRADE_BANDS } from "../../lib/climbs";
</script>

<div class="grade-legend">
  <strong>Pente moyenne</strong>
  <ul class="plain">
    {#each GRADE_BANDS as b (b.from)}
      <li><span class="bar" style:background={b.color} aria-hidden="true"></span>{b.label}</li>
    {/each}
  </ul>
</div>

<style>
  .grade-legend {
    padding: 10px 14px; border-radius: 12px; background: var(--surface); border: 1px solid var(--border);
    box-shadow: 0 4px 14px rgb(0 0 0 / 0.14); font-size: 12px; pointer-events: none;
  }
  strong { display: block; margin-bottom: 6px; }
  ul { display: flex; flex-direction: column; gap: 4px; }
  li { display: flex; align-items: center; gap: 8px; color: var(--text-2); }
  .bar { width: 18px; height: 5px; border-radius: 3px; box-shadow: 0 0 0 1px #f4f1ea; }
</style>
