<script lang="ts">
  // Fiche de la côte choisie : chiffres, actions, profil.
  import type { Snippet } from "svelte";
  import type { Climb } from "../../lib/api";
  import { fmtGrade, fmtLength, gradeColor } from "../../lib/climbs";
  import { fmtShare } from "../../lib/parcours";
  import ElevationProfile from "../race/ElevationProfile.svelte";

  let {
    climb,
    label,
    hoverKm,
    onhover,
    actions,
  }: {
    climb: Climb;
    /** Nom affiché (numéroté si plusieurs côtes s'appellent pareil). */
    label: string;
    /** Point survolé, partagé avec la carte. */
    hoverKm: number | null;
    onhover: (km: number | null) => void;
    actions?: Snippet;
  } = $props();

  const profile = $derived(climb.profile.map((p): [number, number] => [p.km, p.ele_m]));
</script>

<section class="detail" aria-label="Côte choisie">
  <div class="head">
    <div class="title">
      <span class="eyebrow">Côte</span>
      <strong>{label}</strong>
    </div>
    <div class="stat"><strong>{fmtLength(climb.length_m)}</strong><span>longueur</span></div>
    <div class="stat"><strong>{climb.up_m} m</strong><span>D+</span></div>
    <div class="stat">
      <strong><span class="swatch" style:background={gradeColor(climb.grade)} aria-hidden="true"></span>{fmtGrade(climb.grade)}</strong>
      <span>pente moyenne</span>
    </div>
    <div class="stat"><strong>{fmtShare(climb.car_free_share)}</strong><span>sans voiture</span></div>
    {#if actions}<div class="actions">{@render actions()}</div>{/if}
  </div>
  <ElevationProfile {profile} segments={[]} stations={[]} height="130px" cursorKm={hoverKm} {onhover} />
</section>

<style>
  .detail { flex: none; padding: 12px 18px 6px; border-top: 1px solid var(--border); }
  .head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 20px; }
  .title { display: flex; flex-direction: column; line-height: 1.2; margin-right: auto; min-width: 0; }
  .eyebrow { font-size: 12px; font-weight: 600; color: var(--muted); }
  .title strong { font-family: var(--font-display); font-size: 20px; font-weight: 800; overflow-wrap: anywhere; }
  .stat { display: flex; flex-direction: column; line-height: 1.2; }
  .stat strong { display: flex; align-items: center; gap: 6px; font-family: var(--font-display); font-size: 17px; }
  .stat > span { font-size: 12px; color: var(--muted); }
  .swatch { width: 10px; height: 10px; border-radius: 3px; box-shadow: 0 0 0 1.5px #f4f1ea; }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; }
  @container (max-width: 680px) {
    .title, .actions { flex: 1 1 100%; }
  }
</style>
