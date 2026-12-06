<script lang="ts">
  import { onMount, untrack } from "svelte";
  import { api, type RouteProposal } from "../../lib/api";

  /** Fenêtre d'envoi de la proposition dans les parcours Garmin : nom pré-rempli, modifiable. */
  let {
    jobId,
    proposal,
    onclose,
    onsent,
  }: { jobId: string; proposal: RouteProposal; onclose: () => void; onsent: (pointsSent: boolean) => void } = $props();

  const NAME_MAX = 60; // comme `coach/export/garmin_course.py`

  // le nom de départ seulement : la fenêtre est recréée à chaque ouverture
  let name = $state(untrack(() => proposal.name));
  let status = $state<"idle" | "sending" | "error">("idle");
  let message = $state("");
  let field = $state<HTMLInputElement>();

  const canSend = $derived(status !== "sending" && name.trim().length > 0);

  onMount(() => field?.focus());

  async function send(e: SubmitEvent) {
    e.preventDefault();
    if (!canSend) return;
    status = "sending";
    message = "";
    try {
      const sent = await api.parcoursSendToGarmin(jobId, proposal.id, name.trim());
      onsent(sent.points_sent);
    } catch (err) {
      status = "error";
      message = err instanceof Error ? err.message : "Erreur inattendue";
    }
  }

  function keys(e: KeyboardEvent) {
    if (e.key === "Escape" && status !== "sending") {
      e.preventDefault();
      onclose();
    }
  }
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="modal-backdrop over-map" onkeydown={keys}>
  <div class="modal card" role="dialog" aria-modal="true" aria-labelledby="send-watch-title">
    <form class="stack" onsubmit={send}>
      <h2 id="send-watch-title">Envoyer sur la montre</h2>
      <label for="course-name">Nom du parcours</label>
      <input id="course-name" type="text" maxlength={NAME_MAX} bind:value={name} bind:this={field} disabled={status === "sending"} />
      {#if status === "error"}<p class="banner error" role="alert">{message}</p>{/if}
      <div class="row end">
        <button type="button" onclick={onclose} disabled={status === "sending"}>Annuler</button>
        <button type="submit" class="primary" disabled={!canSend}>Envoyer</button>
      </div>
    </form>
  </div>
</div>

<style>
  /* au-dessus des contrôles Leaflet (z-index 1000) et du menu Options (1200) */
  .over-map { z-index: 1300; }
  label { font-size: 12px; font-weight: 600; color: var(--muted); margin-bottom: -8px; }
</style>
