<script lang="ts">
  import type { RouteProposal } from "../../lib/api";
  import { fmtKm, fmtShare, natureLine, poiLine, proposalTitle, repeatLine } from "../../lib/parcours";
  import Icon from "../Icon.svelte";

  let {
    proposal,
    index,
    selected,
    onselect,
    poisAsked = false,
  }: {
    proposal: RouteProposal;
    index: number;
    selected: boolean;
    onselect: () => void;
    /** Option « Passer par un point d'intérêt » cochée dans la demande suivie. */
    poisAsked?: boolean;
  } = $props();

  const nature = $derived(natureLine(proposal));
  const pois = $derived(poiLine(proposal));
  const repeats = $derived(repeatLine(proposal));

  const shares = $derived([
    { label: "Sans voiture", value: proposal.car_free_share, muted: false },
    { label: "Forêt", value: proposal.forest_share, muted: false },
    { label: "Repris", value: proposal.reused_share, muted: true },
  ]);
</script>

<!-- Une fiche = un bouton (contenu en ligne seulement : spans affichés en bloc). -->
<button type="button" class="proposal" class:selected aria-pressed={selected} onclick={onselect}>
  <span class="head">
    <span class="num" aria-hidden="true">{index + 1}</span>
    <span class="sr-only">Proposition {index + 1}</span>
    <strong class="title">{proposalTitle(proposal)}</strong>
    {#if proposal.conforming}
      <span class="badge ok"><Icon name="check" size={13} />Conforme</span>
    {:else}
      <span class="badge ko"><Icon name="alert" size={13} />Hors tolérance</span>
    {/if}
  </span>
  {#if proposal.objective}
    <span class="sub">{fmtKm(proposal.distance_km)} · D+ {proposal.d_plus_m} m</span>
  {/if}
  {#each proposal.issues as issue (issue)}
    <span class="issue">{issue}</span>
  {/each}
  <span class="shares">
    {#each shares as s (s.label)}
      <span class="share">
        <span class="label">{s.label}</span>
        <span class="value">{fmtShare(s.value)}</span>
        <span class="meter" aria-hidden="true"><span class:muted={s.muted} style:width="{Math.round(s.value * 100)}%"></span></span>
      </span>
    {/each}
  </span>
  {#if repeats}<span class="sub">{repeats}</span>{/if}
  {#if nature}<span class="sub">{nature}</span>{/if}
  {#if pois}<span class="sub">{pois}</span>{/if}
  {#if poisAsked && !proposal.objective}<span class="sub">sans objectif</span>{/if}
</button>

<style>
  .proposal {
    display: flex; flex-direction: column; align-items: stretch; gap: 10px; width: 100%; height: auto;
    padding: 12px 14px; text-align: left; border-radius: 14px; background: var(--surface); color: var(--text);
    font-weight: 400;
  }
  .proposal:hover:not(:disabled) { background: var(--surface); border-color: var(--muted); }
  .proposal.selected, .proposal.selected:hover:not(:disabled) {
    border-color: var(--accent); box-shadow: inset 0 0 0 1px var(--accent); background: var(--accent-soft);
  }
  .head { display: flex; align-items: center; gap: 10px; }
  .num {
    width: 28px; height: 28px; border-radius: 50%; display: grid; place-items: center; flex: none;
    background: var(--sunken); color: var(--text-2); font-weight: 700; font-size: 13px;
  }
  /* même orange que le tracé choisi sur la carte, chiffre foncé pour le contraste */
  .selected .num { background: #e2571e; color: #1a0e06; }
  .title { flex: 1 1 auto; font-family: var(--font-display); font-size: 16px; font-weight: 800; }
  .badge {
    display: inline-flex; align-items: center; gap: 4px; flex: none;
    font-size: 12px; font-weight: 600; padding: 2px 8px; border-radius: 999px;
  }
  .badge.ok { color: var(--accent-strong); background: var(--accent-soft); }
  .selected .badge.ok { background: var(--surface); }
  .badge.ko { color: var(--todo); background: var(--todo-soft); }
  .sub { display: block; font-size: 13px; color: var(--text-2); }
  .issue { display: block; font-size: 13px; color: var(--todo); }
  /* libellé au-dessus, valeur en gras : rien ne passe à la ligne, même quand le panneau est étroit */
  .shares { display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr) minmax(0, 1fr); gap: 12px; }
  .share { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .share .label { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .share .value { font-size: 14px; font-weight: 700; color: var(--text); margin-bottom: 2px; }
  .meter { display: block; height: 4px; border-radius: 2px; background: var(--border); overflow: hidden; }
  .meter span { display: block; height: 100%; border-radius: 2px; background: var(--accent); }
  .meter span.muted { background: var(--muted); }
</style>
