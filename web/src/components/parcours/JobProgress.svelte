<script lang="ts">
  import type { JobState } from "../../lib/api";
  import { STAGES, stepIndex, STEPS } from "../../lib/parcours";
  import Icon from "../Icon.svelte";

  let { job, steps, title }: { job: JobState<unknown> | null; steps: typeof STEPS; title: string } = $props();

  const current = $derived(stepIndex(job, steps));
</script>

<div class="progress" role="status">
  <h2>{current < 0 ? "Préparation…" : title}</h2>
  <ol class="steps-list">
    {#each steps as s, i (s.key)}
      {@const st = i < current ? "done" : i === current ? "now" : "todo"}
      <li class={st}>
        <span class="mark" aria-hidden="true">
          {#if st === "done"}<Icon name="check" size={16} />{:else if st === "now"}<span class="spin"></span>{/if}
        </span>
        <span class="label">
          <strong>{st === "done" ? s.done : st === "now" ? STAGES[s.key] : s.todo}</strong>
          {#if st === "now" && job?.detail}<span class="meta">{job.detail}</span>{/if}
        </span>
      </li>
    {/each}
  </ol>
</div>

<style>
  .progress { display: flex; flex-direction: column; gap: 14px; }
  .progress h2 { font-size: 18px; font-weight: 800; }
  .steps-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
  .steps-list li { display: flex; gap: 14px; position: relative; padding-bottom: 18px; }
  .steps-list li:last-child { padding-bottom: 0; }
  .steps-list li:not(:last-child)::before {
    content: ""; position: absolute; left: 13px; top: 30px; bottom: 2px; width: 2px; background: var(--border);
  }
  .steps-list li.done:not(:last-child)::before { background: var(--accent); }
  .mark {
    width: 28px; height: 28px; border-radius: 50%; flex: none; display: grid; place-items: center; box-sizing: border-box;
    border: 2px solid var(--border);
  }
  .done .mark { background: var(--accent); border-color: var(--accent); color: var(--accent-text); }
  .now .mark { border-color: var(--accent); }
  .spin {
    width: 14px; height: 14px; border-radius: 50%; box-sizing: border-box;
    border: 2px solid var(--accent); border-right-color: transparent; animation: spin 0.9s linear infinite;
  }
  @media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
  .label { display: flex; flex-direction: column; padding-top: 3px; }
  .todo .label strong { color: var(--muted); font-weight: 600; }
</style>
