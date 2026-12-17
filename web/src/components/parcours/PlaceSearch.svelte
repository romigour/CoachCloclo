<script lang="ts">
  // Recherche d'un lieu : sur Entrée ou « Rechercher » seulement (la politique de Nominatim
  // interdit l'autocomplétion pendant la frappe).
  import type { Snippet } from "svelte";
  import { api, type LatLon, type Place } from "../../lib/api";
  import Icon from "../Icon.svelte";

  let {
    label,
    onchoose,
    tools,
    focused = false,
  }: {
    label: string;
    onchoose: (p: LatLon, name: string) => void;
    /** Boutons ajoutés au bout du champ. */
    tools?: Snippet;
    /** Prend le focus à l'ouverture. */
    focused?: boolean;
  } = $props();

  let query = $state("");
  let places = $state<Place[]>([]);
  let searchError = $state("");
  let searches = 0; // numéro de la dernière recherche : une réponse plus ancienne est ignorée

  let field = $state<HTMLInputElement>();
  $effect(() => {
    if (focused) field?.focus();
  });

  function edit(e: Event) {
    query = (e.currentTarget as HTMLInputElement).value;
    searches++; // une réponse encore en vol ne concerne plus le texte saisi
    places = [];
    searchError = "";
  }

  async function searchPlaces() {
    const q = query.trim();
    const mine = ++searches;
    places = [];
    searchError = "";
    if (q.length < 2) {
      searchError = "Saisis au moins deux caractères";
      return;
    }
    try {
      const found = await api.parcoursGeocode(q);
      if (mine !== searches) return;
      places = found;
      if (!found.length) searchError = "Aucun lieu trouvé";
    } catch (err) {
      if (mine === searches) searchError = err instanceof Error ? err.message : "Recherche indisponible";
    }
  }

  /** Entrée lance la recherche (sans soumettre le formulaire) ; Échap ferme la liste des lieux. */
  function searchKeys(e: KeyboardEvent) {
    if (e.key === "Enter") {
      e.preventDefault();
      void searchPlaces();
      return;
    }
    closeOnEscape(e);
  }

  /** Échap ferme la liste des lieux (sans vider le champ). */
  function closeOnEscape(e: KeyboardEvent) {
    if (e.key !== "Escape" || !places.length) return;
    e.preventDefault();
    e.stopPropagation(); // la liste seulement, pas ce qui la contient
    searches++; // une réponse encore en vol ne rouvre pas la liste
    places = [];
  }

  function choose(p: Place) {
    onchoose({ lat: p.lat, lon: p.lon }, p.name);
    searches++; // la saisie suivante relance une recherche ; celle-ci est terminée
    places = [];
  }
</script>

<div class="search">
  <div class="field">
    <Icon name="search" />
    <label class="grow">
      <span class="sr-only">{label}</span>
      <input
        type="search"
        placeholder="Ville, adresse…"
        value={query}
        oninput={edit}
        onkeydown={searchKeys}
        autocomplete="off"
        bind:this={field}
      />
    </label>
    <button type="button" class="small soft" onclick={searchPlaces}>Rechercher</button>
    {@render tools?.()}
  </div>
  {#if places.length}
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <ul class="plain places" onkeydown={closeOnEscape}>
      {#each places as p (`${p.lat},${p.lon},${p.name}`)}
        <li><button type="button" class="small ghost" onclick={() => choose(p)}>{p.name}</button></li>
      {/each}
    </ul>
  {/if}
  {#if searchError}<p class="meta error">{searchError}</p>{/if}
</div>

<style>
  .search { position: relative; display: flex; flex-direction: column; gap: 4px; }
  .field {
    display: flex; align-items: center; gap: 8px; min-height: 44px; padding: 0 4px 0 12px;
    border: 1px solid var(--border); border-radius: 10px; background: var(--surface); color: var(--muted);
  }
  .field:focus-within { outline: 2px solid var(--accent); outline-offset: 2px; }
  .grow { flex: 1 1 auto; min-width: 0; display: block; }
  .field input { width: 100%; min-height: 40px; padding: 0; border: 0; background: transparent; outline: none; }
  .field button { flex: none; }
  .places {
    position: absolute; top: 48px; left: 0; right: 0; z-index: 1100; padding: 4px;
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 4px 14px rgb(0 0 0 / 0.12);
  }
  .places button { width: 100%; justify-content: flex-start; text-align: left; height: auto; padding: 6px 10px; }
</style>
