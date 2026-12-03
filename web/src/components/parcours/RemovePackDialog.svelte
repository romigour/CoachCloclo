<script lang="ts">
  import { onMount } from "svelte";
  import { api, type PackView } from "../../lib/api";
  import { fmtTaille } from "../../lib/packs";

  let { pack, onclose, onremoved }: { pack: PackView; onclose: () => void; onremoved: () => void } = $props();

  let refuser = $state(false);
  let busy = $state(false);
  let error = $state("");
  let cancelButton = $state<HTMLButtonElement>();

  onMount(() => cancelButton?.focus());

  async function remove() {
    busy = true;
    error = "";
    try {
      await api.packRemove(pack.id, refuser);
      onremoved();
    } catch (e) {
      error = e instanceof Error ? e.message : "La suppression a échoué";
    } finally {
      busy = false;
    }
  }

  function keys(e: KeyboardEvent) {
    if (e.key === "Escape" && !busy) {
      e.preventDefault();
      onclose();
    }
  }
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="modal-backdrop" onkeydown={keys}>
  <div class="modal card remove" role="dialog" aria-modal="true" aria-labelledby="remove-pack-title">
    <span class="bin" aria-hidden="true">
      <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" />
      </svg>
    </span>
    <h2 id="remove-pack-title">Supprimer le pack {pack.nom} ?</h2>
    <p>
      Les cartes de {pack.nom} et environs{pack.cote_km ? ` (${pack.cote_km} × ${pack.cote_km} km)` : ""} seront retirées de ce poste{#if pack.taille > 0}
        et libéreront <strong>{fmtTaille(pack.taille)}</strong>{/if}. Tes parcours enregistrés et leurs GPX ne changent pas.
    </p>
    <ul>
      <li>Une génération dans cette zone retéléchargera OpenStreetMap (plus lent).</li>
      {#if pack.status === "local"}
        <li>Ce pack n'est pas publié : il faudra le reconstruire pour le retrouver.</li>
      {:else}
        <li>Tu pourras le réinstaller depuis l'onglet Disponibles.</li>
      {/if}
    </ul>
    <label class="check">
      <input type="checkbox" bind:checked={refuser} />
      Ne plus l'installer automatiquement quand je génère dans cette zone
    </label>
    {#if error}<p class="banner error" role="alert">{error}</p>{/if}
    <div class="row end">
      <button type="button" bind:this={cancelButton} onclick={onclose} disabled={busy}>Annuler</button>
      <button type="button" class="danger-fill" onclick={remove} disabled={busy}>Supprimer du poste</button>
    </div>
  </div>
</div>

<style>
  .remove { max-width: 520px; gap: 16px; padding: 28px; }
  .remove h2 { font-size: 22px; font-weight: 800; }
  .remove p, .remove ul { color: var(--text-2); }
  .remove ul { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 6px; }
  .bin { width: 48px; height: 48px; border-radius: 12px; background: var(--danger-soft); color: var(--danger); display: grid; place-items: center; }
  .check { display: flex; align-items: center; gap: 10px; min-height: 44px; }
  .check input { width: 18px; height: 18px; accent-color: var(--accent); flex: none; }
  .danger-fill { background: var(--danger); border-color: var(--danger); color: var(--surface); }
  .danger-fill:hover:not(:disabled) { background: var(--danger); color: var(--surface); filter: brightness(0.92); }
</style>
