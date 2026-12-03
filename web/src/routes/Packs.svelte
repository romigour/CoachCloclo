<script lang="ts">
  import { onDestroy, onMount } from "svelte";
  import { api, ApiError, type LatLon, type PackJob, type PackView, type PacksPage } from "../lib/api";
  import { byTab, fmtCentre, fmtTaille, STATUS_LABEL } from "../lib/packs";
  import Icon from "../components/Icon.svelte";
  import PacksMap from "../components/parcours/PacksMap.svelte";
  import BuildPackForm from "../components/parcours/BuildPackForm.svelte";
  import RemovePackDialog from "../components/parcours/RemovePackDialog.svelte";

  type Tab = "installes" | "disponibles" | "mesPacks";
  const TABS: { key: Tab; label: string }[] = [
    { key: "installes", label: "Installés" },
    { key: "disponibles", label: "Disponibles" },
    { key: "mesPacks", label: "Mes packs" },
  ];
  const EMPTY: Record<Tab, string> = {
    installes: "Aucun pack installé : installe-en un depuis l'onglet Disponibles ou crée le tien.",
    disponibles: "Aucun autre pack au catalogue.",
    mesPacks: "Tu n'as pas encore construit de pack.",
  };
  const STEPS: { title: string; text: string }[] = [
    { title: "GitHub s'ouvre avec le fichier déjà rempli", text: "Connecte-toi à ton compte GitHub : pas besoin de cloner le dépôt ni d'installer Git." },
    { title: "« Propose new file » puis « Create pull request »", text: "GitHub crée ta copie du dépôt et la pull request en deux clics." },
    { title: "Vérification automatique", text: "La CI contrôle le nom, le centre et la taille, et qu'aucun pack ne couvre déjà la zone." },
    { title: "Relecture et fusion par le mainteneur", text: "À la fusion, le pack est construit et ajouté au catalogue." },
    { title: "Disponible pour tout le monde", text: "Ici, le badge passe à « Publié »." },
  ];

  let page = $state<PacksPage | null>(null);
  let tab = $state<Tab>("installes");
  let selectedId = $state<string | null>(null);
  let creating = $state(false);
  let buildCentre = $state<LatLon | null>(null);
  let buildCote = $state(30);
  let removing = $state<PackView | null>(null);
  let job = $state<PackJob | null>(null); // tâche en cours (installation ou construction)
  let error = $state<unknown>(null);
  let note = $state("");
  let refreshing = $state(false);
  let starting = $state(false);
  let proposalUrl = $state<string | null>(null);

  const tabs = $derived(byTab(page?.packs ?? []));
  const list = $derived(tabs[tab]);
  const selected = $derived(list.find((p) => p.id === selectedId) ?? list[0] ?? null);
  const busy = $derived(starting || job !== null);
  const mapPacks = $derived(creating ? (page?.packs ?? []) : list);
  const pick = $derived(creating && buildCentre ? { centre: buildCentre, coteKm: buildCote } : null);
  const buildJob = $derived(job?.kind === "build" ? job : null);
  const errorText = $derived(error ? (error instanceof Error ? error.message : "Erreur inattendue") : "");
  const catalogueLine = $derived.by(() => {
    const at = page?.catalogue_at;
    if (!at) return "Catalogue indisponible";
    const d = new Date(at);
    if (Number.isNaN(d.getTime())) return "Catalogue indisponible";
    return `Catalogue lu le ${d.toLocaleString("fr-FR", { dateStyle: "long", timeStyle: "short" })}`;
  });

  const installing = (p: PackView) => job?.kind === "install" && job.pack_nom === p.nom;
  const zone = (p: PackView) => (p.cote_km ? `${p.cote_km} × ${p.cote_km} km` : null);
  const meta = (p: PackView) => [zone(p), p.taille > 0 ? fmtTaille(p.taille) : null].filter(Boolean).join(" · ") || "Emprise inconnue";
  const tone = (p: PackView) =>
    p.status === "installed" || p.status === "published" ? "ok" : p.status === "available" ? "neutral" : "warn";

  function fmtDate(iso: string): string {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
    const d = m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });
  }

  function choose(t: Tab) {
    tab = t;
    selectedId = null;
    proposalUrl = null;
    if (t !== "mesPacks") creating = false;
  }

  function select(id: string) {
    selectedId = id;
    proposalUrl = null;
  }

  // --- lecture de la liste et suivi de la tâche (toutes les secondes tant qu'elle tourne) ---
  let timer: ReturnType<typeof setTimeout> | undefined;
  let polls = 0; // numéro du suivi en cours : la réponse d'un suivi plus ancien est ignorée
  let destroyed = false;
  const transient = (e: unknown) => e instanceof ApiError && (e.status === 0 || e.status >= 500);

  function apply(next: PacksPage) {
    page = next;
    // une installation ou construction lancée ailleurs (autre onglet) : on la suit aussi
    if (next.job?.status === "running" && !job) {
      job = next.job;
      const mine = ++polls;
      clearTimeout(timer);
      timer = setTimeout(() => follow(mine), 1000);
    }
  }

  async function load(refresh = false) {
    try {
      const next = await api.packs(refresh);
      if (!destroyed) apply(next);
    } catch (e) {
      if (!destroyed) error = e;
    }
  }

  async function follow(mine: number, failures = 0) {
    try {
      const next = await api.packJob();
      if (mine !== polls || destroyed) return;
      if (next?.status === "running") {
        job = next;
        timer = setTimeout(() => follow(mine), 1000);
        return;
      }
      job = null;
      ended(next);
      await load();
    } catch (e) {
      if (mine !== polls || destroyed) return;
      if (transient(e) && failures < 2) {
        timer = setTimeout(() => follow(mine, failures + 1), 1000);
        return;
      }
      job = null;
      error = e;
    }
  }

  function ended(last: PackJob | null) {
    if (!last) return;
    const what = last.kind === "build" ? "construction" : "installation";
    if (last.status === "error") error = new Error(last.error ?? `L'${what} du pack ${last.pack_nom} a échoué`);
    else if (last.status === "cancelled") note = `${what === "construction" ? "Construction" : "Installation"} de ${last.pack_nom} annulée`;
    else if (last.status === "done")
      note = last.kind === "build" ? `Pack ${last.pack_nom} construit et installé` : `Pack ${last.pack_nom} installé`;
  }

  function track() {
    clearTimeout(timer);
    void follow(++polls);
  }

  async function install(p: PackView) {
    error = null;
    note = "";
    starting = true;
    try {
      await api.packInstall(p.id);
      track();
    } catch (e) {
      error = e;
    } finally {
      starting = false;
    }
  }

  async function cancel() {
    error = null;
    try {
      await api.packCancel();
    } catch (e) {
      error = e;
    }
  }

  async function refresh() {
    error = null;
    refreshing = true;
    await load(true);
    refreshing = false;
  }

  function create() {
    error = null;
    note = "";
    tab = "mesPacks";
    creating = true;
    proposalUrl = null;
  }

  function built() {
    creating = false;
    buildCentre = null;
    track();
  }

  async function propose(p: PackView) {
    error = null;
    try {
      const { url } = await api.packProposal(p.id);
      proposalUrl = url;
      window.open(url, "_blank", "noopener");
    } catch (e) {
      error = e;
    }
  }

  function removed() {
    const nom = removing?.nom;
    removing = null;
    selectedId = null;
    note = nom ? `Pack ${nom} supprimé du poste` : "";
    void load();
  }

  onMount(() => {
    void load();
  });

  onDestroy(() => {
    destroyed = true;
    clearTimeout(timer);
  });
</script>

<header class="page-head">
  <div class="head-text">
    <a class="back" href="#/parcours">← Parcours</a>
    <h1>Packs de cartes</h1>
    <p class="meta lead">
      Un pack contient les chemins OpenStreetMap et l'altitude d'une ville et de ses environs : la génération démarre
      sans rien télécharger et fonctionne hors ligne.
    </p>
  </div>
  <div class="row">
    <button type="button" onclick={refresh} disabled={refreshing} aria-busy={refreshing}>
      <Icon name="sync" />Actualiser le catalogue
    </button>
    <button type="button" class="primary" onclick={create}>Créer un pack</button>
  </div>
</header>

{#if errorText}<p class="banner error" role="alert">{errorText}</p>{/if}
{#if note}<p class="banner info" role="status">{note}</p>{/if}

{#if !page}
  {#if !error}<p class="busy">Chargement…</p>{/if}
{:else}
  <div class="tabs" role="tablist" aria-label="Packs">
    {#each TABS as t (t.key)}
      <button
        type="button"
        role="tab"
        id="packs-tab-{t.key}"
        aria-selected={tab === t.key}
        aria-controls="packs-panel"
        class:on={tab === t.key}
        onclick={() => choose(t.key)}
      >
        {t.label} <span class="count">{tabs[t.key].length}</span>
      </button>
    {/each}
  </div>

  <div class="panel" role="tabpanel" id="packs-panel" aria-labelledby="packs-tab-{tab}">
    {#if tab === "disponibles"}<p class="meta">{catalogueLine}</p>{/if}

    {#if tab === "mesPacks" && buildJob}
      <div class="job-box" role="status">
        <span class="busy"><strong>Construction de {buildJob.pack_nom}</strong><span>{buildJob.detail ?? "Préparation…"}</span></span>
        <button type="button" class="small" onclick={cancel}>Annuler</button>
      </div>
    {/if}

    <div class="body">
      <div class="left">
        {#if creating}
          <BuildPackForm bind:centre={buildCentre} bind:coteKm={buildCote} busy={busy} onbuilt={built} />
        {/if}
        {#if list.length}
          <ul class="plain list" aria-label="Packs de l'onglet">
            {#each list as p (p.id)}
              <li class="pack-row" class:on={!creating && selected?.id === p.id}>
                <button type="button" class="pick" aria-pressed={!creating && selected?.id === p.id} onclick={() => select(p.id)}>
                  <span class="ico" aria-hidden="true"><Icon name="map" /></span>
                  <span class="what">
                    <strong>{p.nom}</strong>
                    <span class="meta">{meta(p)}</span>
                  </span>
                  <span class="badge {tone(p)}">{STATUS_LABEL[p.status]}</span>
                </button>
                {#if installing(p) && job}
                  <div class="job-line">
                    <span class="busy meta">{job.detail ?? "Préparation…"}</span>
                    <button type="button" class="small" onclick={cancel}>Annuler</button>
                  </div>
                {/if}
              </li>
            {/each}
          </ul>
        {:else if !creating}
          <p class="card empty">{EMPTY[tab]}</p>
        {/if}
      </div>

      <section class="card side" aria-label={creating ? "Emprise du futur pack" : "Pack choisi"}>
        <div class="map">
          <PacksMap
            packs={mapPacks}
            selected={creating ? null : (selected?.id ?? null)}
            {pick}
            onpick={creating ? (p) => (buildCentre = p) : undefined}
            onselect={(id) => { if (!creating && list.some((p) => p.id === id)) select(id); }}
          />
        </div>

        {#if !creating && selected}
          {@const p = selected}
          <div class="detail">
            <div class="detail-head">
              <h2>{p.nom}</h2>
              <span class="badge {tone(p)}">{STATUS_LABEL[p.status]}</span>
            </div>
            <dl class="facts">
              {#if zone(p)}<div><dt>Zone couverte</dt><dd>{zone(p)}</dd></div>{/if}
              {#if p.centre}<div><dt>Centre</dt><dd>{fmtCentre(p.centre)}</dd></div>{/if}
              {#if p.taille > 0}<div><dt>Taille</dt><dd>{fmtTaille(p.taille)}</dd></div>{/if}
              {#if p.cree_le}<div><dt>Données du</dt><dd>{fmtDate(p.cree_le)}</dd></div>{/if}
            </dl>
            {#if p.refuse}
              <p class="meta">Tu as demandé à ne plus l'installer automatiquement : l'installer ici annule ce choix.</p>
            {/if}
            <div class="row">
              {#if p.installe === false}
                <!-- construit ici, plus installé (cache vidé) : réinstallé depuis son zip -->
                <button type="button" class="primary" onclick={() => install(p)} disabled={busy}>
                  <Icon name="download" />Installer
                </button>
              {/if}
              {#if p.status === "update"}
                <button type="button" class="primary" onclick={() => install(p)} disabled={busy}>Mettre à jour</button>
              {:else if p.status === "available"}
                <button type="button" class="primary" onclick={() => install(p)} disabled={busy}>
                  <Icon name="download" />Installer
                </button>
              {:else if p.status === "local"}
                <button type="button" class="primary" onclick={() => propose(p)}>Proposer sur GitHub</button>
              {/if}
              {#if p.status !== "available"}
                <button type="button" class="danger" onclick={() => (removing = p)} disabled={busy}>Supprimer du poste</button>
              {/if}
            </div>
            {#if p.status === "local" && proposalUrl}
              <p class="meta">
                La page GitHub ne s'est pas ouverte ? <a href={proposalUrl} target="_blank" rel="noopener">Ouvre-la ici</a>.
              </p>
            {/if}
          </div>

          {#if p.status === "local"}
            <div class="steps-box">
              <h3>Ce qui se passe quand tu proposes</h3>
              <ol>
                {#each STEPS as s, i (s.title)}
                  <li>
                    <span class="n" aria-hidden="true">{i + 1}</span>
                    <span class="txt"><strong>{s.title}</strong><span class="meta">{s.text}</span></span>
                  </li>
                {/each}
              </ol>
              <p class="meta">
                On ne propose que trois lignes (nom, centre, rayon), pas le zip : GitHub reconstruit le pack à
                l'identique à partir d'OpenStreetMap.
              </p>
            </div>
          {/if}
        {/if}
      </section>
    </div>
  </div>
{/if}

{#if removing}
  <RemovePackDialog pack={removing} onclose={() => (removing = null)} onremoved={removed} />
{/if}

<style>
  .head-text { display: flex; flex-direction: column; gap: 6px; }
  .back { font-size: 13px; font-weight: 600; text-decoration: none; }
  .lead { max-width: 640px; font-size: 14px; }

  .tabs { display: flex; gap: 24px; border-bottom: 1px solid var(--border); }
  .tabs button {
    min-height: 44px; padding: 0 4px; border: 0; border-bottom: 2px solid transparent; border-radius: 0;
    background: transparent; color: var(--muted);
  }
  .tabs button:hover:not(:disabled) { background: transparent; color: var(--text); }
  .tabs button.on { color: var(--text); border-bottom-color: var(--accent); }
  .count { font-size: 12px; padding: 1px 8px; border-radius: 999px; background: var(--sunken); color: var(--text-2); }

  .panel { display: flex; flex-direction: column; gap: 16px; }
  .job-box {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px;
    padding: 12px 16px; border-radius: 12px; background: var(--accent-soft);
  }

  /* liste à gauche, carte et détail à droite ; empilés quand la place manque */
  .body { display: flex; flex-wrap: wrap; gap: 24px; align-items: flex-start; }
  .left { flex: 1 1 320px; max-width: 440px; min-width: 0; display: flex; flex-direction: column; gap: 16px; }
  .side { flex: 999 1 420px; min-width: 0; padding: 0; overflow: hidden; display: flex; flex-direction: column; }
  @media (max-width: 900px) { .left { max-width: none; } }

  .list { display: flex; flex-direction: column; gap: 8px; }
  .pack-row { border: 1px solid var(--border); border-radius: 14px; background: var(--surface); overflow: hidden; }
  .pack-row.on { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
  .pick {
    width: 100%; min-height: 64px; border: 0; border-radius: 0; padding: 10px 14px; justify-content: flex-start; gap: 12px;
    background: transparent; text-align: left; font-weight: 400;
  }
  .ico { width: 38px; height: 38px; border-radius: 10px; background: var(--accent-soft); color: var(--accent); display: grid; place-items: center; flex: none; }
  .what { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; line-height: 1.3; }
  .what strong { font-size: 15px; }
  .job-line { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 14px 10px; border-top: 1px solid var(--divider); }

  .badge { flex: none; font-size: 12px; font-weight: 600; padding: 3px 10px; border-radius: 999px; white-space: nowrap; }
  .badge.ok { background: var(--accent-soft); color: var(--accent-strong); }
  .badge.warn { background: var(--todo-soft); color: var(--todo); }
  .badge.neutral { background: var(--sunken); color: var(--text-2); }

  .map { position: relative; height: 320px; }
  .map > :global(.packs-map) { position: absolute; inset: 0; }
  .detail { padding: 18px 20px; display: flex; flex-direction: column; gap: 14px; }
  .detail-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  .detail-head h2 { font-size: 20px; font-weight: 800; }
  .facts { margin: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 12px; }
  .facts div { display: flex; flex-direction: column; gap: 2px; }
  .facts dt { font-size: 12px; color: var(--muted); }
  .facts dd { margin: 0; font-weight: 600; }
  button.danger { margin-left: auto; }

  .steps-box { margin: 0 20px 20px; padding: 18px; border-radius: 12px; background: var(--sunken); display: flex; flex-direction: column; gap: 14px; }
  .steps-box h3 { font-size: 16px; font-weight: 800; }
  .steps-box ol { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 14px; }
  .steps-box li { display: flex; gap: 12px; align-items: flex-start; }
  .n {
    width: 28px; height: 28px; border-radius: 50%; flex: none; display: grid; place-items: center;
    background: var(--accent-soft); color: var(--accent-strong); font-weight: 700; font-size: 13px;
  }
  .steps-box li:first-child .n { background: var(--accent); color: var(--accent-text); }
  .txt { display: flex; flex-direction: column; gap: 2px; }
</style>
