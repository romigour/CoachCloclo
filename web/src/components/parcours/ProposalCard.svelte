<script lang="ts">
  import type { RouteProposal } from "../../lib/api";
  import { fmtKm, fmtShare } from "../../lib/parcours";

  let {
    proposal,
    index,
    selected,
    onselect,
  }: { proposal: RouteProposal; index: number; selected: boolean; onselect: () => void } = $props();
</script>

<!-- Une fiche = un bouton (contenu en ligne seulement : spans affichés en bloc). -->
<button type="button" class="proposal" class:selected aria-pressed={selected} onclick={onselect}>
  <span class="head">
    <span class="num" aria-hidden="true">{index + 1}</span>
    <span class="what">
      <span class="eyebrow">Proposition {index + 1}</span>
      <strong class="title">{fmtKm(proposal.distance_km)} · D+ {proposal.d_plus_m} m</strong>
    </span>
  </span>
  {#if proposal.conforming}
    <span class="badge ok">✓ conforme</span>
  {:else}
    <span class="badge ko">⚠ hors tolérance</span>
    {#each proposal.issues as issue (issue)}
      <span class="issue">{issue}</span>
    {/each}
  {/if}
  <span class="shares">
    <span>sans voiture {fmtShare(proposal.car_free_share)}</span>
    <span>repris {fmtShare(proposal.reused_share)}</span>
    <span>forêt {fmtShare(proposal.forest_share)}</span>
  </span>
</button>

<style>
  .proposal {
    display: flex; flex-direction: column; align-items: stretch; gap: 6px; width: 100%; height: auto;
    padding: 12px 14px; text-align: left; border-radius: 14px; background: var(--surface); color: var(--text);
    font-weight: 400;
  }
  .proposal.selected { border-color: var(--accent); box-shadow: inset 0 0 0 1px var(--accent); background: var(--accent-soft); }
  .head { display: flex; align-items: center; gap: 10px; }
  .num {
    width: 26px; height: 26px; border-radius: 50%; display: grid; place-items: center; flex: none;
    background: var(--sunken); color: var(--text-2); font-weight: 700; font-size: 13px;
  }
  .selected .num { background: var(--accent); color: var(--accent-text); }
  .what { display: flex; flex-direction: column; line-height: 1.25; }
  .eyebrow { font-size: 12px; color: var(--muted); }
  .title { font-family: var(--font-display); font-size: 16px; }
  .badge { align-self: flex-start; font-size: 12px; font-weight: 600; padding: 2px 10px; border-radius: 999px; }
  .badge.ok { color: var(--accent-strong); background: var(--accent-soft); }
  .selected .badge.ok { background: var(--surface); }
  .badge.ko { color: var(--todo); background: var(--todo-soft); }
  .issue { display: block; font-size: 13px; color: var(--todo); }
  .shares { display: flex; flex-wrap: wrap; gap: 2px 12px; font-size: 13px; color: var(--text-2); }
</style>
