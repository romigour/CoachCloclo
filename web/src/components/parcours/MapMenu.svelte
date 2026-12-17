<script lang="ts">
  // Menu ouvert par un clic sur la carte : que faire de cet endroit.
  import { onMount, type ComponentProps } from "svelte";
  import Icon from "../Icon.svelte";

  type Item = { key: string; label: string; icon: ComponentProps<typeof Icon>["name"]; disabled?: boolean };
  let {
    x,
    y,
    title,
    items,
    onselect,
    onclose,
  }: {
    /** Endroit du clic, en pixels dans la carte. */
    x: number;
    y: number;
    title: string;
    items: Item[];
    onselect: (key: string) => void;
    /** Échap ou Tab. */
    onclose: () => void;
  } = $props();

  const MARGIN = 8;
  let el = $state<HTMLDivElement>();
  let at = $state<{ left: number; top: number } | null>(null);
  const buttons = () => [...(el?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? [])];

  /** Le menu part du clic, vers la droite et le bas ; de l'autre côté près d'un bord, et toujours dans la carte.
   * Le clic reste ainsi à un coin : un double-clic ne choisit rien par mégarde. */
  function fit(want: number, size: number, room: number): number {
    const last = room - size - MARGIN;
    return want <= last ? want : Math.max(MARGIN, Math.min(want - size, last));
  }
  onMount(() => {
    const box = el?.offsetParent;
    if (el && box) at = { left: fit(x, el.offsetWidth, box.clientWidth), top: fit(y, el.offsetHeight, box.clientHeight) };
    buttons()[0]?.focus({ preventScroll: true });
  });

  function keys(e: KeyboardEvent) {
    const list = buttons();
    const i = list.indexOf(document.activeElement as HTMLButtonElement);
    const next: Record<string, number> = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: list.length - 1 };
    if (e.key in next) list[(next[e.key] + list.length) % list.length]?.focus();
    else if (e.key === "Escape" || e.key === "Tab") onclose();
    else return;
    e.preventDefault();
  }
</script>

<div class="map-menu" role="menu" tabindex="-1" aria-label={title} bind:this={el} onkeydown={keys} style:left="{at?.left ?? x}px" style:top="{at?.top ?? y}px">
  <p aria-hidden="true">{title}</p>
  {#each items as item (item.key)}
    <button type="button" role="menuitem" tabindex="-1" disabled={item.disabled} onclick={() => onselect(item.key)}>
      <Icon name={item.icon} />{item.label}
    </button>
  {/each}
</div>

<style>
  .map-menu {
    position: absolute; z-index: 1000; width: 280px; max-width: calc(100% - 16px); box-sizing: border-box; padding: 8px;
    background: var(--surface); border: 1px solid var(--border); border-radius: 14px; box-shadow: 0 6px 24px rgb(0 0 0 / 0.16);
  }
  p { margin: 0; padding: 5px 12px 7px; font-size: 13px; color: var(--muted); }
  button {
    width: 100%; min-height: 44px; justify-content: flex-start; gap: 12px; padding: 4px 12px; border: 0; border-radius: 10px;
    background: transparent; color: var(--text); text-align: left; font-weight: 600;
  }
  button:hover:not(:disabled), button:focus-visible { background: var(--accent-soft); color: var(--accent-strong); }
</style>
