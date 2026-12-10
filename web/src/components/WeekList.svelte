<script lang="ts">
  import type { Goal, Week } from "../lib/api";
  import { addDays } from "../lib/dates";
  import { STATUS_LABEL, TYPE_SHORT, typeFamily } from "../lib/labels";
  import { formatDuration, totalSeconds } from "../lib/profile";
  import { currentWeek, days } from "../lib/week";

  /** Programme sur téléphone : une carte par semaine, avec ses sept jours en mini-calendrier ; on en déplie une. */
  let {
    weeks,
    today,
    races = [],
    selected = null,
    onselect,
  }: {
    weeks: Week[];
    today: string;
    races?: Goal[];
    selected?: number | null;
    onselect?: (id: number) => void;
  } = $props();

  const MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];
  const DAYS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];
  const dayOf = (iso: string) => Number(iso.slice(8, 10));
  const monthOf = (iso: string) => MONTHS[Number(iso.slice(5, 7)) - 1];

  const current = $derived(currentWeek(weeks, today));
  let opened = $state<number | null | undefined>(undefined); // undefined : la semaine en cours
  const open = $derived(opened === undefined ? (current?.week_index ?? null) : opened);

  let list = $state<HTMLElement | null>(null);
  $effect(() => {
    list?.querySelector(".wl-week.current")?.scrollIntoView?.({ block: "start" });
  });

  function range(w: Week): string {
    const end = addDays(w.week_monday, 6);
    const same = w.week_monday.slice(5, 7) === end.slice(5, 7);
    return `${dayOf(w.week_monday)}${same ? "" : ` ${monthOf(w.week_monday)}`} – ${dayOf(end)} ${monthOf(end)}`;
  }

  function summary(w: Week): string {
    const n = w.sessions.length;
    const secs = w.sessions.map((s) => totalSeconds(s.steps));
    const total = n && secs.every((s) => s != null) ? formatDuration(secs.reduce<number>((a, b) => a + (b ?? 0), 0)) : "";
    const count = n ? `${n} ${n > 1 ? "séances" : "séance"}` : "Aucune séance";
    return total ? `${count} · ${total}` : count;
  }

  const raceOn = (date: string) => races.some((g) => g.race_date === date);
  const position = (w: Week) => (current ? w.week_index - current.week_index : 0);
</script>

<div class="week-list" bind:this={list}>
  {#each weeks as w (w.week_index)}
    {@const delta = position(w)}
    {@const isOpen = open === w.week_index}
    {@const race = days(w).some((d) => raceOn(d.date))}
    <section class="wl-week" class:current={delta === 0} class:past={delta < 0} aria-labelledby="wl-{w.week_index}">
      <button class="wl-head" aria-expanded={isOpen} onclick={() => (opened = isOpen ? null : w.week_index)}>
        <span class="wl-title">
          <strong id="wl-{w.week_index}">Semaine {w.week_index}</strong>
          <span class="meta">{range(w)}</span>
          {#if delta === 0}<span class="tag now">En cours</span>
          {:else if race}<span class="tag race">Course</span>
          {:else if delta === 1}<span class="tag">Prochaine</span>{/if}
        </span>
        <span class="wl-strip" aria-hidden="true">
          {#each days(w) as d, i (d.date)}
            {@const s = d.sessions[0]}
            <span
              class="cell {raceOn(d.date) ? 'race' : s ? typeFamily(s.type) : 'off'}"
              class:done={!!s && d.sessions.every((x) => x.status === "done")}
              class:today={d.date === today}
            >{DAYS[i].charAt(0)}</span>
          {/each}
        </span>
        <span class="meta">{summary(w)}</span>
      </button>
      {#if isOpen}
        <ul class="wl-sessions">
          {#each days(w) as d, i (d.date)}
            {#each d.sessions as s (s.id)}
              <li>
                <button class="wl-session" class:today={d.date === today} aria-pressed={selected === s.id} onclick={() => onselect?.(s.id)}>
                  <span class="d">{DAYS[i]} {dayOf(d.date)}</span>
                  <span class="chip {typeFamily(s.type)}">{TYPE_SHORT[s.type] ?? s.type}</span>
                  <span class="t">{s.title}</span>
                  <span class="m">
                    {#if totalSeconds(s.steps)}<span>{formatDuration(totalSeconds(s.steps)!)}</span>{/if}
                    <span class="st {s.status}">{STATUS_LABEL[s.status]}</span>
                  </span>
                </button>
              </li>
            {/each}
          {/each}
          {#if !w.sessions.length}<li class="meta empty-week">Pas de séance prévue.</li>{/if}
        </ul>
      {/if}
    </section>
  {/each}
</div>

<style>
  .week-list { display: flex; flex-direction: column; gap: 8px; }
  .wl-week { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; overflow: hidden; scroll-margin-top: calc(var(--topbar, 0px) + 72px); }
  .wl-week.current { border: 2px solid var(--hot); }
  .wl-week.past .wl-head { opacity: 0.75; }
  .wl-head {
    width: 100%; min-height: 0; padding: 12px 14px; display: flex; flex-direction: column; align-items: stretch; gap: 8px;
    border: 0; border-radius: 0; background: transparent; color: var(--text); text-align: left; font: inherit;
  }
  .wl-title { display: flex; align-items: baseline; gap: 8px; }
  .wl-title strong { font-family: var(--font-display); font-size: 16px; }
  .tag { margin-left: auto; font-size: 12px; font-weight: 700; color: var(--accent); }
  .tag.now, .tag.race { color: var(--hot-strong); }
  .wl-strip { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; }
  .cell {
    height: 24px; border-radius: 6px; display: grid; place-items: center; font-size: 10px; font-weight: 700;
    background: var(--accent-soft); color: var(--accent-strong);
  }
  .cell.off { background: var(--sunken); color: var(--muted); }
  .cell.quality { background: var(--hot); color: var(--hot-text); }
  .cell.long { background: var(--accent); color: var(--accent-text); }
  .cell.recovery { background: var(--z1); color: #0e2a23; }
  .cell.race { background: var(--focus-bg); color: #ffffff; }
  .cell.done { opacity: 0.5; }
  .cell.today { outline: 2px solid var(--text); outline-offset: 1px; }
  .wl-sessions { list-style: none; margin: 0; padding: 0 8px 8px; display: flex; flex-direction: column; }
  .wl-sessions li + li { border-top: 1px solid var(--divider); }
  .wl-session {
    width: 100%; min-height: 48px; padding: 6px; display: grid; grid-template-columns: 52px auto minmax(0, 1fr) auto; align-items: center; gap: 8px;
    border: 0; border-radius: 10px; background: transparent; color: var(--text); text-align: left; font: inherit;
  }
  .wl-session[aria-pressed="true"] { background: var(--sunken); }
  .wl-session .d { font-size: 12px; font-weight: 700; color: var(--muted); text-transform: uppercase; }
  .wl-session.today .d { color: var(--hot-strong); }
  .wl-session .chip { font-size: 10px; font-weight: 700; padding: 1px 7px; }
  .wl-session .t { font-size: 14px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .wl-session .m { display: flex; flex-direction: column; align-items: flex-end; font-size: 11px; color: var(--text-2); }
  .st { font-weight: 600; color: var(--muted); }
  .st.todo { color: var(--hot-strong); }
  .st.done { color: var(--accent); }
  .st.missed, .st.sync_error { color: var(--danger); }
  .empty-week { padding: 10px 6px; }
</style>
