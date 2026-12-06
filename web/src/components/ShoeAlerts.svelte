<script lang="ts">
  // Bandeau d'usure : une ligne par paire active qui approche (90 %) ou dépasse son seuil, masquable par niveau.
  import { untrack } from "svelte";
  import { api, type Shoe } from "../lib/api";
  import { load as cached } from "../lib/cache";
  import { todayIso } from "../lib/dates";
  import { READONLY } from "../lib/mode";
  import { alertText, visibleAlerts } from "../lib/stats/shoes";
  import ErrorBanner from "./ErrorBanner.svelte";

  let { version = 0, today = todayIso() }: { version?: number; today?: string } = $props();

  let shoes = $state<Shoe[]>([]);
  let busy = $state<string | null>(null);
  let error = $state<unknown>(null);

  // relue à chaque synchro (la version change) ; un échec de lecture n'affiche rien
  $effect(() => {
    version;
    untrack(() => cached("shoes", () => api.statsShoes(), (r) => (shoes = r.shoes ?? []))).catch(() => {});
  });

  const alerts = $derived(visibleAlerts(shoes, today));

  async function hide(shoe: Shoe, level: 1 | 2) {
    busy = shoe.uuid;
    error = null;
    try {
      const saved = await api.hideShoeAlert(shoe.uuid, level);
      shoes = shoes.map((s) => (s.uuid === saved.uuid ? saved : s));
    } catch (e) {
      error = e;
    } finally {
      busy = null;
    }
  }
</script>

{#each alerts as { shoe, state } (shoe.uuid)}
  <div class="banner shoe" role="status">
    <p>{alertText(shoe, state)}</p>
    <div class="actions">
      <a href="#/stats/shoes">Voir mes chaussures</a>
      {#if !READONLY}
        <button class="ghost" onclick={() => hide(shoe, state.level as 1 | 2)} disabled={busy === shoe.uuid}>Masquer</button>
      {/if}
    </div>
  </div>
{/each}
<ErrorBanner {error} />

<style>
  .shoe {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 14px;
    background: var(--hot-soft);
    color: var(--text);
  }
  p { margin: 0; flex: 1 1 260px; }
  .actions { display: flex; align-items: center; gap: 10px; }
  a { color: var(--hot-strong); font-weight: 600; }
  button { color: var(--hot-strong); }
</style>
