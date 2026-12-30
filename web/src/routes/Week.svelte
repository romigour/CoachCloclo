<script lang="ts">
  import { untrack } from "svelte";
  import { api, type Activity, type CoachEvent, type Plan, type Session, type Status, type Week } from "../lib/api";
  import { load as cached } from "../lib/cache";
  import { formatActivity } from "../lib/activity";
  import { goalLabel, nextRace } from "../lib/goals";
  import { addDays, formatDay, todayIso } from "../lib/dates";
  import { STATUS_LABEL, TYPE_SHORT, typeFamily } from "../lib/labels";
  import { formatDuration, totalSeconds } from "../lib/profile";
  import { currentWeek, days, daysUntil, focusSession, openSessions, sessionDate } from "../lib/week";
  import { trailPace, trailSince, usesTrailPace, volumeLine, weekDPlus, weekKm } from "../lib/weekVolume";
  import { currentZones } from "../lib/zones.svelte";
  import ErrorBanner from "../components/ErrorBanner.svelte";
  import SessionCard from "../components/SessionCard.svelte";
  import Icon from "../components/Icon.svelte";
  import EventDialog from "../components/EventDialog.svelte";
  import EventList from "../components/EventList.svelte";
  import InjuryBanner from "../components/InjuryBanner.svelte";
  import RaceDayCard from "../components/RaceDayCard.svelte";
  import { READONLY } from "../lib/mode";
  import AdjustBanner from "../components/AdjustBanner.svelte";
  import ShoeAlerts from "../components/ShoeAlerts.svelte";

  let {
    version = 0,
    status = null,
    today = todayIso(),
    onerror: report,
  }: { version?: number; status?: Status | null; today?: string; onerror?: (e: unknown) => void } = $props();

  let plan = $state<Plan | null>(null);
  let events = $state<CoachEvent[]>([]);
  let eventsError = $state<unknown>(null);
  let weekActivities = $state<{ week: number; list: Activity[] } | null>(null);
  let outings = $state.raw<Activity[]>([]); // sorties trail récentes
  let error = $state<unknown>(null);
  let reloads = $state(0); // incrémenté après chaque action : les activités sont relues avec le plan
  let viewed = $state<number | null>(null); // semaine affichée (null : celle d'aujourd'hui)
  let picked = $state<number | null>(null); // séance choisie dans la semaine affichée
  let declaring = $state(false);
  let generating = $state(false);

  const MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];
  const SHORT_DAYS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];
  const day = (iso: string) => Number(iso.slice(8, 10));
  const month = (iso: string) => MONTHS[Number(iso.slice(5, 7)) - 1];
  const capitalize = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

  const weeks = $derived(plan?.weeks ?? []);
  const current = $derived(plan ? currentWeek(plan.weeks, today) : null);
  const week = $derived(weeks.find((w) => w.week_index === viewed) ?? current);
  const weekIndex = $derived(week?.week_index ?? null);
  // seulement celles de la semaine affichée
  const activities = $derived(weekActivities && weekActivities.week === weekIndex ? weekActivities.list : []);
  const isCurrent = $derived(!!week && week.week_index === current?.week_index);
  const position = $derived(week ? weeks.indexOf(week) : -1);
  const strip = $derived(week ? days(week) : []);

  const focus = $derived.by(() => {
    if (!week) return null;
    const all = week.sessions;
    const chosen = all.find((s) => s.id === picked);
    if (chosen) return chosen;
    if (isCurrent) return focusSession(week, today);
    // autre semaine : sa première séance pas encore faite, sinon sa première séance
    const dated = [...all].sort((a, b) =>
      sessionDate(a, week.week_monday).localeCompare(sessionDate(b, week.week_monday)) || a.order - b.order);
    return dated.find((s) => s.status !== "done") ?? dated[0] ?? null;
  });
  const focusDate = $derived(focus && week ? sessionDate(focus, week.week_monday) : null);

  // compte à rebours : la prochaine course du cycle (voir nextRace)
  const goal = $derived(plan ? nextRace(plan, today) : null);
  const allSessions = $derived(weeks.flatMap((w) => w.sessions));
  // plan à recalculer après un changement d'objectif : le plan précédent reste affiché, en lecture seule
  const stale = $derived(
    !!plan?.cycle && !plan.cycle.plan_accepted && plan.cycle.needs_generation && allSessions.length > 0,
  );

  const done = $derived(week?.sessions.filter((s) => s.status === "done").length ?? 0);
  /** Durée totale prévue d'une semaine, `null` si une séance n'a pas de durée. */
  function weekVolume(w: Week): string | null {
    const secs = w.sessions.map((s) => totalSeconds(s.steps));
    return secs.length && secs.every((s) => s != null) ? formatDuration(secs.reduce<number>((a, b) => a + (b ?? 0), 0)) : null;
  }
  const volume = $derived(week ? weekVolume(week) : null);
  // aperçu de la semaine qui suit celle d'aujourd'hui
  const upcoming = $derived(current ? (weeks[weeks.indexOf(current) + 1] ?? null) : null);
  // km et D+ : toutes les séances de la semaine, faites ou non, comme la durée
  const needsTrail = $derived(!!week?.sessions.some(usesTrailPace));
  const estimate = $derived(
    week
      ? volumeLine(weekKm(week.sessions, currentZones(), trailPace(outings, today)), weekDPlus(week.sessions))
      : "",
  );
  // la semaine renvoie aussi les sorties rattachées à ses séances mais datées d'une autre semaine : on les écarte
  const lastActivity = $derived.by(() => {
    if (!isCurrent || !week) return null;
    const monday = week.week_monday;
    const sunday = addDays(monday, 6);
    const ofWeek = activities.filter((a) => a.date >= monday && a.date <= sunday);
    return ofWeek.sort((a, b) => b.date.localeCompare(a.date))[0] ?? null;
  });

  const heading = $derived.by(() => {
    if (!week || !current) return "";
    const delta = week.week_index - current.week_index;
    if (delta === 0) return "Cette semaine";
    if (delta === 1) return "Semaine prochaine";
    if (delta === -1) return "Semaine dernière";
    return `Semaine ${week.week_index}`;
  });
  const range = $derived.by(() => {
    if (!week) return "";
    const end = addDays(week.week_monday, 6);
    const sameMonth = week.week_monday.slice(5, 7) === end.slice(5, 7);
    return `${day(week.week_monday)}${sameMonth ? "" : ` ${month(week.week_monday)}`} – ${day(end)} ${month(end)}`;
  });

  const racesIn = (w: Week) => (plan?.goals ?? []).filter((g) => g.race_date >= w.week_monday && g.race_date <= addDays(w.week_monday, 6));

  /** Imprévus : l'échec s'affiche dans leur liste, le plan reste lisible. */
  async function loadEvents() {
    try {
      await cached("events", () => api.events(), (list) => (events = list));
      eventsError = null;
    } catch (e) {
      eventsError = e;
    }
  }

  async function load() {
    const eventsRead = loadEvents(); // part avec le plan, sans l'attendre
    try {
      await cached("plan", () => api.plan(), (p) => (plan = p));
    } catch (e) {
      fail(e);
    }
    await eventsRead;
  }

  /** Après une action : relit le plan, les activités et les imprévus. */
  function reload() {
    reloads++;
    return load();
  }

  $effect(() => {
    version; // recharge après chaque synchro
    untrack(load);
  });

  // activités de la semaine affichée (rattachement, « Corriger », dernière sortie)
  // L'indice est un nombre : un nouveau plan ne relance pas la lecture.
  $effect(() => {
    void [version, reloads];
    const idx = weekIndex;
    if (idx == null) return;
    let stale = false;
    untrack(() =>
      cached(
        `activities:${idx}`,
        () => api.activities(idx),
        (list) => {
          if (!stale) weekActivities = { week: idx, list };
        },
      ),
    ).catch(() => {}); // la semaine reste lisible sans ses activités
    return () => {
      stale = true;
    };
  });

  // sorties récentes, seulement si une séance de la semaine dépend de l'allure trail
  $effect(() => {
    version;
    if (!needsTrail) return;
    untrack(() => cached("trail", () => api.trailActivities(trailSince(today)), (list) => (outings = list)))
      .catch(() => {}); // sans elles, l'allure des zones sert d'estimation
  });

  function show(w: Week | undefined) {
    if (!w) return;
    viewed = w.week_index;
    picked = null;
  }

  function goProposal() {
    location.hash = "#/proposal";
  }

  function fail(e: unknown) {
    error = e;
    report?.(e);
  }

  async function generate() {
    error = null;
    generating = true;
    try {
      await api.generate();
      await reload();
    } catch (e) {
      fail(e);
    } finally {
      generating = false;
    }
  }

  const duration = (s: Session) => {
    const t = totalSeconds(s.steps);
    return t ? formatDuration(t) : "";
  };
</script>

<header class="page-head week-head">
  <div>
    <p class="eyebrow">
      {capitalize(formatDay(today))}{#if current && plan}{" · "}Semaine {current.week_index} sur {plan.weeks.length}{/if}
    </p>
    <h1>Ma semaine</h1>
  </div>
  <div class="row">
    {#if !READONLY && plan?.cycle?.plan_accepted}
      <button class="ghost" onclick={() => (declaring = true)}>Signaler un imprévu</button>
    {/if}
    {#if plan?.cycle && allSessions.length && (plan.cycle.plan_accepted || stale)}
      <a class="head-link" href="#/program"><Icon name="calendar" size={16} /> Programme complet</a>
    {/if}
    {#if goal}
      <div class="goal-pill">
        <span class="goal-what"><span class="meta">Objectif</span><strong>{goalLabel(goal)}{goal.type === "trail" ? ` · ${goal.d_plus_m} m D+` : ""}</strong></span>
        <span class="countdown">J-{daysUntil(today, goal.race_date)}</span>
      </div>
    {/if}
  </div>
</header>

<ErrorBanner {error} onpin={reload} />
<ShoeAlerts {version} {today} />

{#if !READONLY && declaring && plan?.cycle}
  <EventDialog
    cycle={plan.cycle}
    weeks={plan.weeks}
    sessions={openSessions(plan.weeks, today)}
    {today}
    onclose={() => (declaring = false)}
    onproposal={() => {
      declaring = false;
      goProposal();
    }}
  />
{/if}

{#if plan}
  {#if !plan.cycle}
    <p class="card">
      Aucun objectif pour l'instant.
      {#if READONLY}À faire depuis l'ordinateur.{:else}<a href="#/goal">Créer un objectif</a>{/if}
    </p>
  {:else if !plan.cycle.plan_accepted && !stale}
    <p class="card">
      Ton plan n'est pas encore validé.
      {#if READONLY}À faire depuis l'ordinateur.{:else}<a href="#/goal">Relire le brouillon</a>{/if}
    </p>
  {:else}
    {#if stale}
      <section class="card row spread" aria-label="Plan à recalculer">
        <p>Le plan doit être recalculé pour tenir compte de tes objectifs. En attendant, voici le plan précédent.</p>
        {#if READONLY}
          <span class="meta">À faire depuis l'ordinateur</span>
        {:else}
          <button class="primary" onclick={generate} disabled={generating}>Générer</button>
        {/if}
      </section>
      {#if generating}<p class="card busy" role="status">Claude construit ton plan… (cela peut prendre quelques minutes)</p>{/if}
    {/if}

    <AdjustBanner cycle={plan.cycle} onproposal={goProposal} />

    {#if status?.pending_proposal_id != null}
      {#if READONLY}
        <p class="proposal-banner">Une proposition d'ajustement t'attend sur l'ordinateur</p>
      {:else}
        <a class="proposal-banner" href="#/proposal">
          <span class="bubble"><Icon name="chat" size={18} /></span>
          <span class="what"><strong>Claude propose des changements à ton plan</strong><span>À valider ou refuser</span></span>
          <span class="go">Examiner <Icon name="arrow" size={16} /></span>
        </a>
      {/if}
    {/if}

    <InjuryBanner injury={plan.open_injury ?? null} {today} onproposal={goProposal} onresumed={reload} />

    <!-- sur téléphone, la séance mise en avant passe au-dessus de la semaine (voir .week-layout) -->
    <div class="week-layout">
    {#if week}
      <section class="stack week-block" aria-labelledby="week-heading">
        <div class="week-nav">
          <div class="row">
            <button class="square" aria-label="Semaine précédente" disabled={position <= 0} onclick={() => show(weeks[position - 1])}>
              <Icon name="prev" />
            </button>
            <div class="week-title">
              <h2 id="week-heading">{heading}</h2>
              <span class="meta">{range}{heading !== `Semaine ${week.week_index}` ? ` · S${week.week_index}` : ""}</span>
            </div>
            <button class="square" aria-label="Semaine suivante" disabled={position >= weeks.length - 1} onclick={() => show(weeks[position + 1])}>
              <Icon name="next" />
            </button>
            {#if !isCurrent && current}
              <button class="soft" onclick={() => show(current)}>Revenir à cette semaine</button>
            {/if}
          </div>
          <div class="timeline" role="group" aria-label="Aller à une semaine du plan">
            {#each weeks as w (w.week_index)}
              {@const race = racesIn(w).length > 0}
              <button
                class:past={current && w.week_index < current.week_index}
                class:now={w.week_index === current?.week_index}
                class:race
                aria-label="Semaine {w.week_index}{race ? ' (course)' : ''}"
                aria-current={w.week_index === week.week_index ? "true" : undefined}
                onclick={() => show(w)}
              >
                <span class="seg"></span>
                <span class="n">{race ? "J" : w.week_index}</span>
              </button>
            {/each}
          </div>
        </div>

        <div class="week-days">
          {#each strip as d (d.date)}
            {@const races = (plan.goals ?? []).filter((g) => g.race_date === d.date)}
            <div class="wday" class:today={d.date === today} class:off={!d.sessions.length && !races.length}>
              <span class="d">
                {SHORT_DAYS[(new Date(`${d.date}T00:00:00Z`).getUTCDay() + 6) % 7]} {day(d.date)}
                {#if d.date === today}<span class="today-tag">Auj.</span>{/if}
              </span>
              {#each races as g (g.id)}<RaceDayCard goal={g} />{/each}
              {#each d.sessions as s (s.id)}
                <button class="wsession" class:past={s.status === "done"} aria-pressed={focus?.id === s.id} onclick={() => (picked = s.id)}>
                  <span class="chip {typeFamily(s.type)}">{TYPE_SHORT[s.type] ?? s.type}</span>
                  <span class="t">{s.title}</span>
                  <span class="foot">
                    <span>{duration(s)}</span>
                    {#if !stale}<span class="st {s.status}">{STATUS_LABEL[s.status]}</span>{/if}
                  </span>
                </button>
              {:else}
                {#if !races.length}<span class="rest-label">Repos</span>{/if}
              {/each}
            </div>
          {/each}
        </div>
        {#if isCurrent && upcoming}
          <a class="next-week" href="#/program">
            <span class="what">
              <span class="label">Semaine suivante · S{upcoming.week_index}</span>
              <span>{upcoming.sessions.length} {upcoming.sessions.length > 1 ? "séances" : "séance"}{weekVolume(upcoming) ? ` · ${weekVolume(upcoming)}` : ""}</span>
            </span>
            <span class="go">Tout le programme <Icon name="next" size={16} /></span>
          </a>
        {/if}
      </section>
    {/if}

    <div class="focus-row">
      <section class="focus" aria-label="Séance sélectionnée">
        {#if focus && week}
          <SessionCard
            session={focus}
            weekMonday={week.week_monday}
            large
            when={`${focusDate === today ? "Aujourd'hui · " : ""}${capitalize(formatDay(focusDate ?? week.week_monday))} · S${week.week_index}`}
            readonly={stale}
            {activities}
            trail={trailPace(outings, today)}
            onchanged={reload}
            onerror={fail}
          />
        {:else}
          <p class="when">{isCurrent ? "Aujourd'hui" : `Semaine ${week?.week_index ?? ""}`}</p>
          <div class="stack rest">
            <h2>{isCurrent ? "Repos aujourd'hui" : "Aucune séance"}</h2>
            <p>{isCurrent ? "Plus aucune séance prévue cette semaine. Le repos fait partie du plan." : "Pas de séance prévue cette semaine-là."}</p>
            {#if weeks[position + 1]}
              <button class="primary" onclick={() => show(weeks[position + 1])}>Voir la semaine suivante</button>
            {/if}
          </div>
        {/if}
      </section>

      <div class="side">
        {#if week}
          <section class="card stack" aria-label="Bilan de la semaine">
            <span class="meta">Semaine {week.week_index} sur {weeks.length}</span>
            <p class="tally"><strong>{done}</strong><span class="of">/{week.sessions.length}</span> <span>séances faites</span></p>
            {#if week.sessions.length}
              <div class="dots" aria-hidden="true">
                {#each week.sessions as s (s.id)}<span class={s.status}></span>{/each}
              </div>
            {/if}
            {#if volume}<p class="meta">{volume} d'entraînement prévues</p>{/if}
            {#if estimate}<p class="meta">{estimate}</p>{/if}
          </section>
        {/if}
        {#if isCurrent}
          <section class="card stack" aria-label="Dernière activité">
            <span class="meta">Dernière activité</span>
            {#if lastActivity}
              <p>{formatActivity(lastActivity)}{#if lastActivity.avg_hr} · FC moy. {lastActivity.avg_hr}{/if}</p>
              <p class="meta">{lastActivity.session_id != null ? "Rattachée à une séance du plan" : "Pas rattachée à une séance"}</p>
            {:else}
              <p class="empty">Aucune activité cette semaine.</p>
            {/if}
          </section>
        {/if}
      </div>
    </div>
    </div>

    <EventList list={events} readError={eventsError} {today} onproposal={goProposal} onchanged={reload} />
  {/if}
{:else if !error}
  <p class="busy">Chargement…</p>
{/if}
