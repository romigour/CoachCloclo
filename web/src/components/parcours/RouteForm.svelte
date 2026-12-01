<script lang="ts">
  import { api, type LatLon, type Place, type RouteRequest } from "../../lib/api";

  let {
    kind = $bindable("loop"),
    start,
    end,
    busy,
    onpick,
    onstart,
    onreset,
    ongenerate,
  }: {
    kind?: RouteRequest["kind"];
    start: LatLon | null;
    end: LatLon | null;
    busy: boolean;
    /** Lieu choisi dans la recherche : départ, ou arrivée d'un A→B dont le départ est placé. */
    onpick: (p: LatLon) => void;
    /** « Ma position » : toujours le départ. */
    onstart: (p: LatLon) => void;
    onreset: () => void;
    ongenerate: (req: RouteRequest) => void;
  } = $props();

  let distance = $state<number | null>(10);
  let elevation = $state<RouteRequest["elevation"]["mode"]>("flat");
  let dPlus = $state<number | null>(150);
  let carFree = $state(true);
  let forest = $state(false);

  const distanceOk = $derived(typeof distance === "number" && distance >= 3 && distance <= 60);
  const dPlusOk = $derived(elevation !== "target" || (typeof dPlus === "number" && dPlus >= 0));

  // Un A→B n'a pas de D+ cible (seulement Plat ou Max).
  $effect(() => {
    if (kind === "a_to_b" && elevation === "target") elevation = "flat";
  });
  const pointsOk = $derived(!!start && (kind === "loop" || !!end));
  const ready = $derived(pointsOk && (kind === "a_to_b" || distanceOk) && dPlusOk && !busy);

  // --- recherche d'un lieu : sur Entrée ou « Rechercher » seulement (la politique de
  // Nominatim interdit l'autocomplétion pendant la frappe) ---
  let query = $state("");
  let places = $state<Place[]>([]);
  let searchError = $state("");
  let searches = 0; // numéro de la dernière recherche : une réponse plus ancienne est ignorée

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
    searches++; // une réponse encore en vol ne rouvre pas la liste
    places = [];
  }

  function choose(p: Place) {
    onpick({ lat: p.lat, lon: p.lon });
    searches++; // la saisie suivante relance une recherche ; celle-ci est terminée
    places = [];
  }

  // --- « Ma position » ---
  let locating = $state(false);
  let locateError = $state("");

  function locate() {
    locateError = "";
    if (!("geolocation" in navigator)) {
      locateError = "Géolocalisation indisponible sur cet appareil";
      return;
    }
    locating = true;
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        locating = false;
        onstart({ lat: pos.coords.latitude, lon: pos.coords.longitude });
      },
      () => {
        locating = false;
        locateError = "Position introuvable : autorise la localisation ou clique sur la carte";
      },
      { enableHighAccuracy: true, timeout: 10000 },
    );
  }

  const fmtPoint = (p: LatLon) =>
    `${p.lat.toLocaleString("fr-FR", { maximumFractionDigits: 5 })} ; ${p.lon.toLocaleString("fr-FR", { maximumFractionDigits: 5 })}`;

  function submit(e: Event) {
    e.preventDefault();
    if (!ready || !start) return;
    const loop = kind === "loop";
    ongenerate({
      kind,
      start,
      ...(loop ? {} : { end }),
      distance_km: loop ? distance : null,
      elevation: elevation === "target" ? { mode: "target", d_plus_m: dPlus } : { mode: elevation },
      terrain: { car_free: carFree, forest },
      count: loop ? 5 : 3,
    });
  }
</script>

<form class="card stack route-form" onsubmit={submit}>
  <div class="row">
    <div class="segmented" role="radiogroup" aria-label="Type de parcours">
      <label><input type="radio" bind:group={kind} value="loop" /><span>Boucle</span></label>
      <label><input type="radio" bind:group={kind} value="a_to_b" /><span>A→B</span></label>
    </div>
    <div class="search">
      <div class="search-row">
        <label class="sr-label">
          <span class="sr">Rechercher un lieu</span>
          <input
            type="search"
            placeholder="Rechercher un lieu"
            value={query}
            oninput={edit}
            onkeydown={searchKeys}
            autocomplete="off"
          />
        </label>
        <button type="button" onclick={searchPlaces}>Rechercher</button>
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
    <button type="button" onclick={locate} disabled={locating}>{locating ? "Localisation…" : "Ma position"}</button>
  </div>
  {#if locateError}<p class="meta error">{locateError}</p>{/if}

  <div class="row points">
    <span>
      <strong>Départ :</strong>
      {start ? fmtPoint(start) : "clique sur la carte, cherche un lieu ou utilise Ma position"}
    </span>
    {#if kind === "a_to_b"}
      <span>
        <strong>Arrivée :</strong>
        {end ? fmtPoint(end) : start ? "clique à nouveau sur la carte" : "à placer après le départ"}
      </span>
    {/if}
    {#if start || end}
      <button type="button" class="small ghost" onclick={onreset}>Effacer les points</button>
    {/if}
  </div>

  <div class="row fields">
    {#if kind === "loop"}
      <label class="num">
        Distance (km)
        <input type="number" min="3" max="60" step="0.1" bind:value={distance} />
      </label>
    {/if}
    <div class="elevation">
      <span class="field-label">Dénivelé</span>
      <div class="segmented" role="radiogroup" aria-label="Dénivelé">
        <label><input type="radio" bind:group={elevation} value="flat" /><span>Plat</span></label>
        {#if kind === "loop"}
          <label><input type="radio" bind:group={elevation} value="target" /><span>Cible</span></label>
        {/if}
        <label><input type="radio" bind:group={elevation} value="max" /><span>Max</span></label>
      </div>
    </div>
    {#if elevation === "target"}
      <label class="num">
        D+ visé (m)
        <input type="number" min="0" step="1" bind:value={dPlus} />
      </label>
    {/if}
  </div>

  <div class="row spread">
    <div class="row">
      <label class="inline"><input type="checkbox" bind:checked={carFree} />Sans voiture</label>
      <label class="inline"><input type="checkbox" bind:checked={forest} />Forêt de préférence</label>
    </div>
    <button type="submit" class="primary" disabled={!ready}>Générer</button>
  </div>
  {#if kind === "loop" && !distanceOk}<p class="meta error">Distance entre 3 et 60 km.</p>{/if}
</form>

<style>
  .search { position: relative; flex: 1 1 220px; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
  .search input { width: 100%; box-sizing: border-box; }
  .search-row { display: flex; gap: 6px; min-width: 0; }
  .sr-label { display: block; flex: 1 1 auto; min-width: 0; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
  .places {
    position: absolute; top: 100%; left: 0; right: 0; z-index: 1000; margin-top: 4px; padding: 4px;
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 4px 14px rgb(0 0 0 / 0.12);
  }
  .places button { width: 100%; justify-content: flex-start; text-align: left; height: auto; padding: 6px 10px; }
  .points { font-size: 13px; color: var(--text-2); gap: 6px 18px; }
  .fields { align-items: flex-end; gap: 14px 20px; }
  .num input { width: 110px; }
  .elevation { display: flex; flex-direction: column; gap: 6px; }
  .field-label { font-weight: 600; }
</style>
