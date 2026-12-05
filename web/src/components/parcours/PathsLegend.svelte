<script lang="ts">
  // Légende de la couche des chemins : une ligne par classe, puis la forêt et les tronçons non reliés.
  import { FOREST_COLOR, PATH_CLASSES, UNLINKED_COLOR } from "../../lib/parcours";
</script>

<ul class="legend" aria-label="Légende des chemins">
  {#each PATH_CLASSES as c (c.cls)}
    <li><svg width="22" height="8" aria-hidden="true"><line x1="1" y1="4" x2="21" y2="4" stroke={c.color} stroke-width="3" stroke-dasharray={c.dash ?? ""} /></svg>{c.label}</li>
  {/each}
  <li>
    <svg width="22" height="10" aria-hidden="true">
      <line x1="1" y1="5" x2="21" y2="5" stroke={FOREST_COLOR} stroke-width="7" /><line x1="1" y1="5" x2="21" y2="5" stroke={PATH_CLASSES[0].color} stroke-width="3" />
    </svg>Forêt
  </li>
  <li><svg width="22" height="8" aria-hidden="true"><line x1="1" y1="4" x2="21" y2="4" stroke={UNLINKED_COLOR} stroke-width="3" /></svg>Non relié au départ</li>
</ul>

<style>
  .legend {
    margin: 0; padding: 10px 12px; list-style: none; display: flex; flex-direction: column; gap: 4px;
    border-radius: 12px; background: var(--surface); color: var(--text-2); border: 1px solid var(--border);
    box-shadow: 0 4px 14px rgb(0 0 0 / 0.14); font-size: 12px;
  }
  li { display: flex; align-items: center; gap: 8px; white-space: nowrap; }
  svg { flex: none; }
</style>
