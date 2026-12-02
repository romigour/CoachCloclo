<script lang="ts">
  import { api, type RouteProposal } from "../../lib/api";
  import Icon from "../Icon.svelte";

  /** Envoi de la proposition dans les parcours Garmin : bouton, puis panneau avec le nom (pré-rempli, modifiable). */
  let { jobId, proposal }: { jobId: string; proposal: RouteProposal } = $props();

  const NAME_MAX = 60; // comme `coach/export/garmin_course.py`

  let open = $state(false);
  let name = $state("");
  let status = $state<"idle" | "sending" | "sent" | "error">("idle");
  let message = $state("");

  const canSend = $derived(status !== "sending" && name.trim().length > 0);

  function show() {
    name = proposal.name;
    status = "idle";
    message = "";
    open = true;
  }

  async function send(e: SubmitEvent) {
    e.preventDefault();
    if (!canSend) return;
    status = "sending";
    try {
      await api.parcoursSendToGarmin(jobId, proposal.id, name.trim());
      status = "sent";
    } catch (err) {
      status = "error";
      message = err instanceof Error ? err.message : "Erreur inattendue";
    }
  }
</script>

<button type="button" class="send" aria-expanded={open} onclick={() => (open ? (open = false) : show())}>
  <Icon name="upload" />Envoyer sur la montre
</button>
{#if open}
  <form class="send-panel" onsubmit={send}>
    <label for="course-name">Nom du parcours</label>
    <div class="row">
      <input id="course-name" type="text" maxlength={NAME_MAX} bind:value={name} disabled={status === "sending"} />
      <button type="submit" class="primary" disabled={!canSend}>Envoyer</button>
      <button type="button" class="ghost" onclick={() => (open = false)}>Annuler</button>
    </div>
    {#if status === "sent"}
      <p class="notice" role="status">Parcours envoyé : synchronise ta montre pour le retrouver dans Navigation</p>
    {:else if status === "error"}
      <p class="notice error" role="alert">{message}</p>
    {/if}
  </form>
{/if}

<style>
  .send { padding: 0 18px; }
  .send-panel { flex: 1 1 100%; display: flex; flex-direction: column; gap: 6px; padding: 10px 0 4px; }
  .send-panel label { font-size: 12px; font-weight: 600; color: var(--muted); }
  .row { display: flex; flex-wrap: wrap; gap: 8px; }
  .row input { flex: 1 1 240px; min-width: 0; }
  .send-panel .notice { margin: 0; }

  @container (max-width: 680px) {
    .send { flex: 1 1 100%; }
  }
</style>
