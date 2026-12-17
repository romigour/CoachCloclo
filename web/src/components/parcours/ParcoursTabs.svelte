<script lang="ts">
  import { PARCOURS_TABS, type ParcoursTab } from "../../lib/parcoursTabs";

  let { tab }: { tab: ParcoursTab } = $props();
</script>

<nav class="tabs" aria-label="Parcours">
  {#each PARCOURS_TABS as t (t.key)}
    <a href={t.hash} class:on={t.key === tab} aria-current={t.key === tab ? "page" : undefined}>{t.label}</a>
  {/each}
</nav>

<style>
  .tabs { display: flex; gap: 4px; overflow-x: auto; border-bottom: 1px solid var(--border); scrollbar-width: none; }
  a {
    flex: none; padding: 10px 14px; color: var(--text-2); font-weight: 500; text-decoration: none;
    border-bottom: 2px solid transparent;
  }
  a:hover { color: var(--text); }
  a.on { color: var(--text); font-weight: 700; border-bottom-color: var(--accent); }
</style>
