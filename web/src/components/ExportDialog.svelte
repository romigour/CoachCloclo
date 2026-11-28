<script lang="ts">
  import { api, type Session } from "../lib/api";
  import { defaultExportDate, formatDay, todayIso, weekDays } from "../lib/dates";

  let {
    session,
    weekMonday,
    mode = "export",
    today = todayIso(),
    onclose,
    ondone,
    onerror,
  }: {
    session: Session;
    weekMonday: string;
    mode?: "export" | "move";
    today?: string;
    onclose?: () => void;
    ondone?: () => void;
    onerror?: (e: unknown) => void;
  } = $props();

  // jamais de date passée : le backend la refuserait
  const available = () => weekDays(weekMonday).filter((d) => d >= today);
  const days = $derived(available());
  const preferred = () => {
    const d =
      session.status !== "missed" && session.scheduled_date && weekDays(weekMonday).includes(session.scheduled_date)
        ? session.scheduled_date
        : defaultExportDate(weekMonday, session.suggested_day);
    return available().includes(d) ? d : (available()[0] ?? d);
  };

  let date = $state(preferred());
  // lap manuel : proposé seulement à l'envoi d'une séance avec répétitions
  let lapManual = $state(false);
  const hasRepeats = $derived(session.steps.some((s) => "repeat" in s));
  let warnings = $state<string[]>([]);
  let busy = $state(false);
  let checkSeq = 0;

  // vérification à chaque changement de date ; les avertissements ne bloquent jamais
  $effect(() => {
    const d = date;
    if (!days.length) return;
    const seq = ++checkSeq;
    api
      .exportCheck(session.id, d)
      .then((r) => {
        if (seq === checkSeq) warnings = r.warnings;
      })
      .catch((e) => {
        if (seq === checkSeq) onerror?.(e);
      });
  });

  async function submit() {
    busy = true;
    try {
      if (mode === "move") await api.moveSession(session.id, date);
      else await api.exportSession(session.id, date, lapManual);
      ondone?.();
    } catch (e) {
      onerror?.(e);
    } finally {
      busy = false;
    }
  }
</script>

<div class="modal-backdrop">
  <div class="modal card" role="dialog" aria-label={mode === "move" ? "Changer le jour de la séance" : "Envoyer la séance sur la montre"}>
    <h2>{mode === "move" ? "Changer de jour" : "Envoyer sur la montre"}</h2>
    <p class="meta">{session.title}</p>
    {#if days.length}
      <label>
        Jour
        <select bind:value={date}>
          {#each days as d}
            <option value={d}>{formatDay(d)}</option>
          {/each}
        </select>
      </label>
    {:else}
      <p class="warning" role="status">Cette semaine est passée : aucun jour disponible.</p>
    {/if}
    {#if mode === "export" && hasRepeats}
      <label class="check">
        <input type="checkbox" bind:checked={lapManual} />
        Lap manuel : échauffement et récups se terminent au bouton Lap
      </label>
    {/if}
    {#each warnings as w}
      <p class="warning" role="status">{w}</p>
    {/each}
    <div class="row end">
      <button class="primary" onclick={submit} disabled={busy || !days.length}>{mode === "move" ? "Déplacer" : "Envoyer"}</button>
      <button onclick={() => onclose?.()}>Annuler</button>
    </div>
  </div>
</div>

<style>
  .check { flex-direction: row; align-items: center; gap: 6px; }
</style>
