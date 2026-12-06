<script lang="ts">
  import { onDestroy } from "svelte";
  import type { RouteProposal } from "../../lib/api";
  import Icon from "../Icon.svelte";
  import SendToWatchDialog from "./SendToWatchDialog.svelte";

  /** Envoi de la proposition dans les parcours Garmin : bouton, fenêtre d'envoi, puis bandeau de confirmation éphémère. */
  let { jobId, proposal }: { jobId: string; proposal: RouteProposal } = $props();

  const TOAST_MS = 6000;

  let open = $state(false);
  let sent = $state(false);
  let pointsSent = $state(true);
  let timer: ReturnType<typeof setTimeout> | undefined;

  function handleSent(withPoints: boolean) {
    open = false;
    pointsSent = withPoints;
    sent = true;
    clearTimeout(timer);
    timer = setTimeout(() => (sent = false), TOAST_MS);
  }

  onDestroy(() => clearTimeout(timer));
</script>

<button type="button" class="send" aria-haspopup="dialog" onclick={() => (open = true)}>
  <Icon name="upload" />Envoyer sur la montre
</button>
{#if open}
  <SendToWatchDialog {jobId} {proposal} onclose={() => (open = false)} onsent={handleSent} />
{/if}
{#if sent}
  <p class="sent-toast" role="status">
    Parcours envoyé : synchronise ta montre pour le retrouver dans Navigation
    {#if !pointsSent}<br />Points remarquables non acceptés par Garmin : parcours envoyé sans eux{/if}
  </p>
{/if}

<style>
  .send { padding: 0 18px; }
  .sent-toast {
    position: fixed; left: 50%; bottom: 24px; transform: translateX(-50%); z-index: 1300;
    max-width: calc(100vw - 32px); margin: 0; padding: 12px 18px; border-radius: 12px;
    background: var(--text); color: var(--bg); box-shadow: 0 6px 20px rgb(0 0 0 / 0.18);
  }

  @container (max-width: 680px) {
    .send { flex: 1 1 100%; }
  }
</style>
