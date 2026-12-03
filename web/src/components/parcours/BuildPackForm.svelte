<script lang="ts">
  import { api, type LatLon, type Place } from "../../lib/api";
  import { fmtCentre, slugNom, tailleEstimee } from "../../lib/packs";
  import Icon from "../Icon.svelte";

  let {
    onbuilt,
    centre = $bindable(null),
    coteKm = $bindable(30),
    busy = false,
  }: {
    onbuilt: () => void;
    /** Centre du futur pack : lieu choisi ou clic sur la carte (la page le partage avec la carte). */
    centre?: LatLon | null;
    coteKm?: number;
    /** Une installation ou une construction tourne déjà : pas de seconde tâche. */
    busy?: boolean;
  } = $props();

  const SIZES = [20, 30, 40, 60] as const;
  const NOM_RE = /^[a-z0-9][a-z0-9-]{1,39}$/;

  let query = $state("");
  let places = $state<Place[]>([]);
  let searchError = $state("");
  let searches = 0; // numéro de la dernière recherche : une réponse plus ancienne est ignorée
  let nom = $state("");
  let sending = $state(false);
  let error = $state("");

  const nomOk = $derived(NOM_RE.test(nom));
  const ready = $derived(nomOk && !!centre && !busy && !sending);
  const mois = new Date().toISOString().slice(0, 7);

  async function search() {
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
    } catch (e) {
      if (mine === searches) searchError = e instanceof Error ? e.message : "Recherche indisponible";
    }
  }

  function searchKeys(e: KeyboardEvent) {
    if (e.key === "Enter") {
      e.preventDefault();
      void search();
    } else if (e.key === "Escape" && places.length) {
      e.preventDefault();
      searches++;
      places = [];
    }
  }

  /** Lieu choisi : il fixe le centre et propose un nom (la partie avant la première virgule). */
  function choose(p: Place) {
    searches++;
    places = [];
    const court = p.name.split(",")[0].trim();
    query = court;
    centre = { lat: p.lat, lon: p.lon };
    nom = slugNom(court);
  }

  async function submit(e: Event) {
    e.preventDefault();
    if (!ready || !centre) return;
    sending = true;
    error = "";
    try {
      await api.packBuild({ nom, lat: centre.lat, lon: centre.lon, cote_km: coteKm });
      onbuilt();
    } catch (err) {
      error = err instanceof Error ? err.message : "La construction n'a pas pu démarrer";
    } finally {
      sending = false;
    }
  }
</script>

<form class="build card" onsubmit={submit} aria-labelledby="build-title">
  <h2 id="build-title">Créer un pack</h2>
  <p class="meta">
    Choisis une ville et la taille du carré. L'app télécharge OpenStreetMap et l'altitude, construit le pack et
    l'installe. Tu pourras ensuite le proposer à tout le monde.
  </p>

  <div class="field">
    <label for="build-lieu">Ville ou lieu</label>
    <div class="search">
      <input id="build-lieu" type="search" bind:value={query} onkeydown={searchKeys} autocomplete="off" placeholder="Épinal, Gérardmer…" />
      <button type="button" class="small soft" onclick={search}>Rechercher</button>
    </div>
    {#if places.length}
      <ul class="plain places">
        {#each places as p (`${p.lat},${p.lon},${p.name}`)}
          <li><button type="button" class="small ghost" onclick={() => choose(p)}>{p.name}</button></li>
        {/each}
      </ul>
    {/if}
    {#if searchError}<p class="meta error">{searchError}</p>{/if}
    <p class="hint">
      {centre ? `Centre : ${fmtCentre([centre.lat, centre.lon])}` : "Ou clique sur la carte pour placer le centre."}
    </p>
  </div>

  <div class="field">
    <label for="build-nom">Nom du pack</label>
    <input id="build-nom" type="text" bind:value={nom} autocomplete="off" spellcheck="false" maxlength="40" />
    <p class="hint" class:error={nom !== "" && !nomOk}>
      {#if nom !== "" && !nomOk}
        Minuscules, chiffres et tirets, de 2 à 40 caractères.
      {:else}
        Minuscules, sans espace : il devient <code>{nom || "nom"}-{mois}</code>.
      {/if}
    </p>
  </div>

  <div class="field" role="group" aria-labelledby="build-cote">
    <span id="build-cote" class="label">Taille du carré</span>
    <div class="sizes">
      {#each SIZES as km (km)}
        <button type="button" class:on={coteKm === km} aria-pressed={coteKm === km} onclick={() => (coteKm = km)}>{km} km</button>
      {/each}
    </div>
  </div>

  <dl class="facts">
    <div><dt>Zone couverte</dt><dd>{coteKm} × {coteKm} km</dd></div>
    <div><dt>Taille estimée</dt><dd>{tailleEstimee(coteKm)}</dd></div>
  </dl>

  {#if error}<p class="banner error" role="alert">{error}</p>{/if}

  <button type="submit" class="primary" disabled={!ready}><Icon name="download" />Construire le pack</button>
</form>

<style>
  .build { display: flex; flex-direction: column; gap: 18px; }
  .build h2 { font-size: 18px; font-weight: 800; }
  .field { display: flex; flex-direction: column; gap: 6px; }
  .field label, .label { font-size: 13px; font-weight: 600; color: var(--text-2); }
  .field input {
    min-height: 44px; padding: 0 14px; border-radius: 10px; border: 1px solid var(--border); background: var(--surface);
    color: var(--text); font: 400 14px var(--font-text); box-sizing: border-box; width: 100%;
  }
  .search { display: flex; gap: 8px; align-items: center; }
  .search input { flex: 1 1 auto; min-width: 0; }
  .places { display: flex; flex-direction: column; gap: 2px; padding: 4px; border: 1px solid var(--border); border-radius: 10px; }
  .places button { width: 100%; justify-content: flex-start; text-align: left; }
  .hint { font-size: 12px; color: var(--muted); }
  .hint.error { color: var(--danger); }
  .sizes { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
  .sizes button { padding: 0 6px; }
  .sizes button.on { background: var(--accent); border-color: var(--accent); color: var(--accent-text); }
  .facts { margin: 0; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; padding: 16px; border-radius: 12px; background: var(--sunken); }
  .facts div { display: flex; flex-direction: column; gap: 2px; }
  .facts dt { font-size: 12px; color: var(--muted); }
  .facts dd { margin: 0; font-size: 15px; font-weight: 600; }
</style>
