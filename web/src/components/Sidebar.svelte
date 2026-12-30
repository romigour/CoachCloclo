<script lang="ts">
  import type { GarminState, Status } from "../lib/api";
  import Icon from "./Icon.svelte";
  import { READONLY } from "../lib/mode";

  let {
    route,
    status,
    garmin = "checking",
    syncing = false,
    lastSync = null,
    onsync,
    onretry,
  }: {
    route: string | null;
    status: Status | null;
    garmin?: GarminState;
    syncing?: boolean;
    lastSync?: Date | null;
    onsync?: () => void;
    /** Garmin injoignable : relit son état. */
    onretry?: () => void;
  } = $props();

  const GARMIN = {
    checking: "Vérification de Garmin…",
    ok: "Garmin connecté",
    auth_required: "Connexion Garmin requise",
    unavailable: "Garmin indisponible",
  } as const;

  const time = (d: Date) => d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
</script>

<aside class="sidebar">
  <div class="brand">
    <img class="brand-mark" src="{import.meta.env.BASE_URL}logo.svg" alt="" width="30" height="30" />
    CoachCloclo
  </div>

  <nav class="nav" aria-label="Navigation principale">
    <a href="#/week" class:active={route === "week" || route === "proposal"} aria-current={route === "week" ? "page" : undefined}>
      <Icon name="today" /> <span class="nav-long">Ma semaine</span><span class="nav-short" aria-hidden="true">Semaine</span>
      {#if status?.pending_proposal_id != null}
        <span class="count" aria-label="1 proposition en attente">1</span>
      {/if}
    </a>
    <a href="#/program" class:active={route === "program"} aria-current={route === "program" ? "page" : undefined}>
      <Icon name="calendar" /> Programme
    </a>
    {#if status?.next_goal}
      <a href="#/race" class:active={route === "race"} aria-current={route === "race" ? "page" : undefined}>
        <Icon name="race" /> Jour J
      </a>
    {/if}
    <a href="#/stats" class:active={route === "stats"} aria-current={route === "stats" ? "page" : undefined}>
      <Icon name="chart" /> <span class="nav-long">Statistiques</span><span class="nav-short" aria-hidden="true">Stats</span>
    </a>
    {#if !READONLY}
      <a href="#/parcours" class:active={route === "parcours" || route === "packs"} aria-current={route === "parcours" ? "page" : undefined}>
        <Icon name="map" /> Parcours
      </a>
    {/if}
    {#if READONLY}
      <a href="#/connection" class:active={route === "connection"} aria-current={route === "connection" ? "page" : undefined}>
        <Icon name="settings" /> Connexion
      </a>
    {:else}
      <a href="#/goal" class:active={route === "goal"} aria-current={route === "goal" ? "page" : undefined}>
        <Icon name="flag" /> Objectifs
      </a>
      <a href="#/setup" class:active={route === "setup"} aria-current={route === "setup" ? "page" : undefined}>
        <Icon name="settings" /> Réglages
      </a>
    {/if}
  </nav>

  {#if status && !READONLY}
    <div class="garmin-box">
      <div class="garmin-head">
        <span class="state">
          <span class="dot" class:ok={garmin === "ok"} class:ko={garmin !== "ok" && garmin !== "checking"}></span>
          <span class="state-label">{GARMIN[garmin]}</span>
        </span>
        {#if garmin === "ok"}
          {@const label = syncing ? "Synchronisation…" : "Synchroniser"}
          <button class="icon" class:spinning={syncing} onclick={() => onsync?.()} disabled={syncing} aria-busy={syncing} aria-label={label} title={label}>
            <Icon name="sync" size={16} />
          </button>
        {/if}
      </div>
      {#if garmin === "ok"}
        {#if lastSync}<span class="meta">Dernière synchro à {time(lastSync)}</span>{/if}
      {:else if garmin === "auth_required"}
        <a class="more" href="#/setup">Se connecter</a>
      {:else if garmin === "unavailable"}
        <button type="button" class="small more" onclick={() => onretry?.()}>Réessayer</button>
      {/if}
    </div>
  {/if}
</aside>
