<script lang="ts">
  import { api, type LatLon, type Place, type RouteRequest } from "../../lib/api";
  import { requestSummary } from "../../lib/parcours";
  import Icon from "../Icon.svelte";

  let {
    kind = $bindable("loop"),
    distance = $bindable(10),
    elevation = $bindable("flat"),
    dPlus = $bindable(150),
    start,
    end,
    startName = null,
    endName = null,
    busy,
    onpick,
    onstart,
    onreset,
    ongenerate,
  }: {
    kind?: RouteRequest["kind"];
    /** Longueur de la boucle (km) : partagée avec la page, qui dessine la zone explorée. */
    distance?: number | null;
    /** Mode de dénivelé et D+ visé : réglables par la page (parcours prérempli depuis une séance). */
    elevation?: RouteRequest["elevation"]["mode"];
    dPlus?: number | null;
    start: LatLon | null;
    end: LatLon | null;
    /** Nom du lieu choisi dans la recherche ; nul pour un point placé sur la carte. */
    startName?: string | null;
    endName?: string | null;
    busy: boolean;
    /** Lieu choisi dans la recherche : départ, ou arrivée d'un aller simple dont le départ est placé. */
    onpick: (p: LatLon, name?: string) => void;
    /** « Ma position » : toujours le départ. */
    onstart: (p: LatLon) => void;
    onreset: () => void;
    ongenerate: (req: RouteRequest) => void;
  } = $props();

  let carFree = $state(true);
  let forest = $state(false);

  /** Clé `localStorage` de l'option « Passer par un point d'intérêt » (`"1"` / `"0"`). */
  const POIS_KEY = "parcours.pois";
  function savedPois(): boolean {
    try {
      return localStorage.getItem(POIS_KEY) !== "0";
    } catch {
      return true;
    }
  }
  let pois = $state(savedPois());
  function setPois(on: boolean) {
    pois = on;
    try {
      localStorage.setItem(POIS_KEY, on ? "1" : "0");
    } catch {
      // stockage indisponible : le choix vaut pour cette session seulement
    }
  }

  const PRESETS: { km: number; label: string }[] = [
    { km: 5, label: "5 km" },
    { km: 10, label: "10 km" },
    { km: 15, label: "15 km" },
    { km: 21.1, label: "Semi" },
  ];
  const HINTS: Record<RouteRequest["elevation"]["mode"], string> = {
    flat: "Le moins de montée possible.",
    target: "Un dénivelé positif proche de la cible.",
    max: "Le plus de montée possible.",
  };

  const loop = $derived(kind === "loop");
  const distanceOk = $derived(typeof distance === "number" && distance >= 3 && distance <= 60);
  const dPlusOk = $derived(elevation !== "target" || (typeof dPlus === "number" && dPlus >= 0));

  // Un aller simple n'a pas de D+ cible (seulement Plat ou Max).
  $effect(() => {
    if (kind === "a_to_b" && elevation === "target") elevation = "flat";
  });
  const pointsOk = $derived(!!start && (loop || !!end));
  const ready = $derived(pointsOk && (!loop || distanceOk) && dPlusOk && !busy);
  const count = $derived(loop ? 5 : 3);

  function request(): RouteRequest {
    return {
      kind,
      start: start ?? { lat: 0, lon: 0 },
      ...(loop ? {} : { end }),
      distance_km: loop ? distance : null,
      elevation: elevation === "target" ? { mode: "target", d_plus_m: dPlus } : { mode: elevation },
      terrain: { car_free: carFree, forest },
      count,
      pois: loop && pois,
    };
  }
  const summary = $derived.by(() => {
    if (loop && !distanceOk) return "";
    const s = requestSummary(request());
    return `${s.title} · ${s.detail}`;
  });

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
    onpick({ lat: p.lat, lon: p.lon }, p.name);
    searches++; // la saisie suivante relance une recherche ; celle-ci est terminée
    places = [];
  }

  // --- « Ma position » ---
  let locating = $state(false);
  let locateError = $state("");
  const locateLabel = $derived(locating ? "Localisation…" : "Utiliser ma position");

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
    ongenerate(request());
  }
</script>

<form class="route-form" onsubmit={submit}>
  <div class="body">
    <section class="step">
      <h2><span class="n" aria-hidden="true">1</span>{loop ? "Départ" : "Départ et arrivée"}</h2>
      <div class="search">
        <div class="field">
          <Icon name="search" />
          <label class="grow">
            <span class="sr-only">Rechercher un lieu</span>
            <input
              type="search"
              placeholder="Ville, adresse…"
              value={query}
              oninput={edit}
              onkeydown={searchKeys}
              autocomplete="off"
            />
          </label>
          <button type="button" class="small soft" onclick={searchPlaces}>Rechercher</button>
          <button
            type="button"
            class="small ghost locate"
            class:busy={locating}
            onclick={locate}
            disabled={locating}
            aria-label={locateLabel}
            title={locateLabel}
          >
            <Icon name="locate" />
          </button>
        </div>
        {#if locateError}<p class="meta error">{locateError}</p>{/if}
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

      {#if start}
        <div class="points">
          <div class="point">
            <span class="dot start" aria-hidden="true"></span>
            <span class="what">
              <strong>{startName ?? "Point placé sur la carte"}</strong>
              <span>{loop ? "Départ et arrivée de la boucle" : "Départ"}{startName ? "" : ` · ${fmtPoint(start)}`}</span>
            </span>
            <button type="button" class="square ghost" aria-label="Effacer les points" title="Effacer les points" onclick={onreset}>
              <Icon name="close" />
            </button>
          </div>
          {#if !loop}
            {#if end}
              <div class="point">
                <span class="dot end" aria-hidden="true"></span>
                <span class="what">
                  <strong>{endName ?? "Point placé sur la carte"}</strong>
                  <span>Arrivée{endName ? "" : ` · ${fmtPoint(end)}`}</span>
                </span>
              </div>
            {:else}
              <p class="meta">Arrivée : clique sur la carte ou cherche un lieu.</p>
            {/if}
          {/if}
        </div>
      {:else}
        <p class="meta">Clique sur la carte ou cherche un lieu pour placer le départ.</p>
      {/if}
    </section>

    <section class="step">
      <h2><span class="n" aria-hidden="true">2</span>Parcours</h2>
      <div class="segmented full" role="radiogroup" aria-label="Type de parcours">
        <label><input type="radio" bind:group={kind} value="loop" /><span><Icon name="loop" />Boucle</span></label>
        <label><input type="radio" bind:group={kind} value="a_to_b" /><span><Icon name="oneway" />Aller simple</span></label>
      </div>

      {#if loop}
        <div class="sub">
          <div class="distance">
            <label for="parcours-distance">Distance</label>
            <span class="num">
              <input id="parcours-distance" type="number" min="3" max="60" step="0.1" bind:value={distance} />
              <span aria-hidden="true">km</span>
            </span>
          </div>
          <div class="chips presets" role="group" aria-label="Longueurs rapides">
            {#each PRESETS as p (p.km)}
              <button type="button" aria-pressed={distance === p.km} onclick={() => (distance = p.km)}>{p.label}</button>
            {/each}
          </div>
          {#if !distanceOk}<p class="meta error">Distance entre 3 et 60 km.</p>{/if}
        </div>
      {/if}

      <div class="sub">
        <span class="field-label">Dénivelé</span>
        <div class="segmented full" role="radiogroup" aria-label="Dénivelé">
          <label><input type="radio" bind:group={elevation} value="flat" /><span>Plat</span></label>
          {#if loop}
            <label><input type="radio" bind:group={elevation} value="target" /><span>Cible</span></label>
          {/if}
          <label><input type="radio" bind:group={elevation} value="max" /><span>Max</span></label>
        </div>
        <p class="meta">{HINTS[elevation]}</p>
        {#if elevation === "target"}
          <label class="dplus">
            D+ visé (m)
            <input type="number" min="0" step="1" bind:value={dPlus} />
          </label>
        {/if}
      </div>
    </section>

    <section class="step">
      <h2><span class="n" aria-hidden="true">3</span>Préférences</h2>
      <div class="pref">
        <span class="what">
          <label for="parcours-car-free">Sans voiture</label>
          <span id="parcours-car-free-hint">Chemins, pistes et rues calmes</span>
        </span>
        <input id="parcours-car-free" type="checkbox" role="switch" class="switch" aria-describedby="parcours-car-free-hint" bind:checked={carFree} />
      </div>
      <div class="pref">
        <span class="what">
          <label for="parcours-forest">Forêt de préférence</label>
          <span id="parcours-forest-hint">Bois et parcs quand c'est possible</span>
        </span>
        <input id="parcours-forest" type="checkbox" role="switch" class="switch" aria-describedby="parcours-forest-hint" bind:checked={forest} />
      </div>
      {#if loop}
        <div class="pref">
          <span class="what">
            <label for="parcours-pois">Passer par un point d'intérêt</label>
            <span id="parcours-pois-hint">Un belvédère, un château, une cascade… à aller voir</span>
          </span>
          <input
            id="parcours-pois"
            type="checkbox"
            role="switch"
            class="switch"
            aria-describedby="parcours-pois-hint"
            checked={pois}
            onchange={(e) => setPois(e.currentTarget.checked)}
          />
        </div>
      {/if}
    </section>
  </div>

  <div class="foot">
    {#if summary}<p class="meta">{summary}</p>{/if}
    <button type="submit" class="primary go" disabled={!ready}>Générer {count} propositions</button>
  </div>
</form>

<style>
  .route-form { display: flex; flex-direction: column; min-height: 100%; }
  .body { flex: 1 1 auto; padding: 20px 20px 8px; display: flex; flex-direction: column; gap: 26px; }
  .step { display: flex; flex-direction: column; gap: 12px; }
  .step h2 { display: flex; align-items: center; gap: 8px; font-size: 15px; }
  .n {
    width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center; flex: none;
    background: var(--accent); color: var(--accent-text); font: 700 12px/1 var(--font-text);
  }
  .sub { display: flex; flex-direction: column; gap: 8px; }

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

  .points { display: flex; flex-direction: column; gap: 6px; }
  .point { display: flex; align-items: center; gap: 10px; padding: 8px 4px 8px 14px; border-radius: 12px; background: var(--accent-soft); }
  .point .what { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; line-height: 1.3; }
  .point .what span { font-size: 12px; color: var(--text-2); overflow-wrap: anywhere; }
  .point button { border-color: transparent; color: var(--accent-strong); }
  .dot { width: 14px; height: 14px; border-radius: 50%; flex: none; box-shadow: 0 0 0 3px var(--surface); }
  .dot.start { background: var(--accent); }
  .dot.end { background: var(--text); }
  /* « Ma position » : icône seule, juste après Rechercher */
  .locate { width: 36px; min-height: 36px; padding: 0; border-color: transparent; color: var(--accent); }
  .locate.busy :global(svg) { animation: pulse 1s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: 0.3; } }
  @media (prefers-reduced-motion: reduce) { .locate.busy :global(svg) { animation: none; } }

  .segmented.full { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; }
  .segmented.full label { display: flex; }
  .segmented.full span { flex: 1 1 auto; display: flex; align-items: center; justify-content: center; gap: 8px; }

  .distance { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  .num { display: inline-flex; align-items: baseline; gap: 6px; font-weight: 700; color: var(--muted); }
  .num input {
    width: 88px; text-align: right; font: 800 20px var(--font-display); color: var(--text);
  }
  .presets button { min-height: 36px; padding: 0 12px; font-size: 13px; }
  .field-label { font-weight: 600; }
  .dplus input { width: 120px; }

  .pref { display: flex; align-items: center; gap: 12px; min-height: 52px; }
  .pref .what { flex: 1 1 auto; display: flex; flex-direction: column; line-height: 1.3; }
  .pref label { font-weight: 600; cursor: pointer; }
  .pref .what span { font-size: 12px; color: var(--muted); }

  .foot {
    margin-top: auto; position: sticky; bottom: 0; padding: 14px 20px 18px; display: flex; flex-direction: column; gap: 8px;
    background: var(--surface); border-top: 1px solid var(--divider);
  }
  .go { width: 100%; min-height: 48px; font-size: 15px; }
</style>
