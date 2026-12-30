import type { Weekday } from "./dates";
import { noteWrite } from "./cache";
import { READONLY } from "./mode";

export class ApiError extends Error {
  code: string;
  detail: unknown;
  status: number;
  constructor(code: string, detail: unknown, status = 0) {
    super(describe(code, detail));
    this.code = code;
    this.detail = detail;
    this.status = status;
  }
}

/** Erreur qui bloque toute l'application, pas seulement l'action en cours : connexion Garmin ou PIN à redonner. */
export function isAccessError(e: unknown): boolean {
  return e instanceof ApiError && (e.code === "garmin_auth" || e.code === "pin_required");
}

/** Message lisible : `detail` peut être une chaîne ou une liste {loc, msg} (validation 422). */
function describe(code: string, detail: unknown): string {
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail)) {
    const parts = detail.map((d) => {
      if (typeof d === "string") return d;
      const field = Array.isArray(d?.loc) ? d.loc.filter((x: unknown) => x !== "body").join(".") : "";
      const msg = d?.msg ?? "valeur invalide";
      return field ? `${field} : ${msg}` : msg;
    });
    if (parts.length) return parts.join(" ; ");
  }
  return `Erreur (${code})`;
}

export type Step = {
  kind: "warmup" | "active" | "recovery" | "cooldown";
  duration_s?: number | null;
  distance_m?: number | null;
  zone?: string | null;
};
export type StepGroup = { repeat: number; steps: Step[] };

/** Zones calculées côté serveur : allure en s/km (borne rapide puis lente), FC en bpm. */
export type Zones = {
  pace: Record<string, [number, number]> | null;
  hr: Record<string, [number, number]>;
  source: string[];
};

export type SessionStatus = "todo" | "exported" | "done" | "missed" | "sync_error";

export type Session = {
  id: number;
  order: number;
  type: string;
  title: string;
  description: string;
  target_kind: "pace" | "hr";
  status: SessionStatus;
  suggested_day: Weekday;
  sport: "run" | "bike";
  /** D+ prévu par Claude (m). */
  d_plus_m?: number | null;
  scheduled_date: string | null;
  chaining_note: string | null;
  steps: (Step | StepGroup)[];
  sync_error: string | null;
};

export type Priority = "principal" | "secondaire" | "plaisir";

/** Objectif de course (une course, sans les réglages du plan qui sont portés par le cycle). */
export type Goal = {
  id: number;
  type: "route" | "trail";
  distance_km: number;
  d_plus_m: number;
  race_date: string;
  priority: Priority;
  status: "active" | "done" | "archived";
  target_time_s: number | null;
  target_source: "user" | "claude" | null;
  gpx_summary: Record<string, unknown> | null;
  /** Précisions de l'athlète, transmises à Claude ; absentes des anciennes réponses. */
  notes?: string | null;
  /** Bloc ou courses rapprochées (« Bloc avec … ») ; calculé par le serveur, absent en lecture seule. */
  proximity_label?: string | null;
};

/** Cycle d'entraînement : un plan et ses réglages, jusqu'à la course qui le termine. */
export type Cycle = {
  id: number;
  status: "active" | "done";
  plan_start: string;
  end_date: string;
  sessions_per_week: number;
  available_days: string[];
  long_run_day: string | null;
  include_bike: boolean;
  plan_accepted: boolean;
  needs_generation: boolean;
  /** Objectifs changés : mise à jour de l'entraînement à lancer (« Mettre à jour l'entraînement »). */
  adjust_due: boolean;
  /** Séances rattachées en attente d'analyse par Claude (« Analyser avec Claude »). */
  pending_done: number;
};

/** Corps de PATCH /api/cycle : seuls les champs modifiés ; `long_run_day: ""` retire le jour imposé.
 * Changer `sessions_per_week` régénère la suite du plan (réponse : `proposal_id: null`, `regenerated: true`). */
export type PlanSettingsInput = {
  available_days?: string[];
  long_run_day?: string;
  include_bike?: boolean;
  sessions_per_week?: number;
};

/** Corps de POST /api/cycle/next : réglages du plan et nombre de séances par semaine (2 à 7). */
export type NextCycleInput = PlanSettingsInput & { sessions_per_week?: number };

export type Activity = {
  id: number;
  date: string;
  type_key: string;
  duration_s: number | null;
  distance_m: number | null;
  d_plus_m: number | null;
  avg_hr: number | null;
  session_id: number | null;
  match_source: string | null;
};

export type Verdict = "in" | "fast" | "slow" | "hr_high" | "hr_low";

/** Un tour brut de la montre (sans le `raw` Garmin). */
export type Lap = {
  index: number;
  duration_s: number;
  distance_m: number;
  avg_hr: number | null;
  max_hr: number | null;
  avg_pace_s_km: number | null;
  step_order: number | null;
};

/** Une étape à plat (itérations dépliées) avec son prévu et son réalisé. */
export type StepResult = {
  group: number;
  iteration: number | null;
  position: number;
  kind: "warmup" | "active" | "recovery" | "cooldown";
  planned_duration_s: number | null;
  planned_distance_m: number | null;
  zone: string | null;
  target_low: number | null;
  target_high: number | null;
  done: boolean;
  duration_s: number | null;
  distance_m: number | null;
  avg_pace_s_km: number | null;
  avg_hr: number | null;
  verdict: Verdict | null;
};

export type StepComparison = {
  followed_workout: boolean;
  target_kind: "pace" | "hr";
  steps: StepResult[];
  laps: Lap[];
};

export type Comparison =
  | { available: false; reason: "no_activity" | "no_laps" }
  | ({ available: true } & StepComparison);

/** Famille de sport normalisée côté serveur. */
export type Family = "run" | "trail" | "bike" | "swim" | "strength" | "walk" | "other";

/** Résultat de course rattaché à une activité (tous les champs sont optionnels côté saisie). */
export type RaceInfo = {
  name: string | null;
  official_time_s: number | null;
  overall_rank: number | null;
  overall_total: number | null;
  category: string | null;
  category_rank: number | null;
  category_total: number | null;
};

/** Ligne de /api/stats/activities. */
export type StatActivity = {
  id: number;
  garmin_id: number;
  date: string;
  start: string | null;
  name: string | null;
  family: Family;
  type_key: string;
  duration_s: number | null;
  distance_m: number | null;
  d_plus_m: number | null;
  avg_hr: number | null;
  max_hr: number | null;
  vo2max: number | null;
  hr_zones_s: number[] | null;
  race: RaceInfo | null;
  /** Calories Garmin de la séance (kcal), métabolisme de base compris. */
  calories: number | null;
  /** Calories moins le métabolisme de base pendant la séance. */
  active_calories: number | null;
};

export type ShoeActivity = { date: string; distance_m: number };

/** Paire de chaussures Garmin (`GET /api/stats/shoes`), avec le masquage de son alerte. */
export type Shoe = {
  uuid: string;
  name: string;
  status: "active" | "retired";
  first_use: string | null;
  distance_m: number;
  max_distance_m: number | null;
  alert_hidden_level: 0 | 1 | 2;
  alert_hidden_max_m: number | null;
  activities: ShoeActivity[];
};

export type PersonalRecord = {
  kind: "1k" | "1mile" | "5k" | "10k" | "half" | "marathon" | "longest_run";
  value: number;
  garmin_activity_id: number | null;
  date: string | null;
};

export type HistoryState = {
  status: "idle" | "running" | "done" | "error";
  /** Activités ajoutées par le dernier import (0 si tout était déjà en base). */
  imported: number;
  error: string | null;
  /** Nombre d'activités en base ; nul si la base est indisponible (inconnu, pas zéro). */
  total: number | null;
  /** Fin de l'import courant s'il a abouti (ISO) ; nul pendant un import, après une erreur ou s'il n'y en a jamais eu. */
  finished_at: string | null;
};

export type Week = { week_index: number; week_monday: string; sessions: Session[] };
export type EventKind = "unavailable" | "injury" | "light_week" | "fatigue";

/** Imprévu déclaré (GET /api/cycle/events). */
export type CoachEvent = {
  id: number;
  kind: EventKind;
  start_date: string;
  end_date: string | null;
  max_sessions: number | null;
  days: string[] | null;
  session_id: number | null;
  note: string | null;
};

/** Corps de POST /api/cycle/events. */
export type EventInput = {
  kind: EventKind;
  start_date?: string;
  end_date?: string;
  max_sessions?: number;
  days?: string[];
  session_id?: number;
  note?: string;
};

/** L'imprévu est enregistré même si Claude échoue : `proposal_id` est alors nul et `error` renseigné. */
export type EventResult = { event_id: number; proposal_id: number | null; error: string | null };

/** Plan du cycle actif : `goals` tombent dans le cycle, `horizon` au-delà (du plus proche au plus lointain). */
export type Plan = {
  cycle: Cycle | null;
  goals: Goal[];
  horizon: Goal[];
  weeks: Week[];
  open_injury?: CoachEvent | null;
};

/** Cible du cycle : son premier Principal (comme `cycle_end` côté serveur), sinon la course du dernier
 * jour, sinon le dernier objectif du cycle. Un Plaisir le lendemain du Principal prolonge la fin du cycle
 * sans en devenir la cible. */
export function cycleGoal(plan: Pick<Plan, "cycle" | "goals">): Goal | null {
  const cycle = plan.cycle;
  if (!cycle) return null;
  const inCycle = [...plan.goals]
    .filter((g) => g.race_date <= cycle.end_date)
    .sort((a, b) => a.race_date.localeCompare(b.race_date) || a.id - b.id);
  return (
    inCycle.find((g) => g.priority === "principal") ??
    plan.goals.find((g) => g.race_date === cycle.end_date) ??
    plan.goals.at(-1) ??
    null
  );
}

/** Connexion Garmin ; `checking` tant que GET /api/garmin/state n'a pas répondu. */
export type GarminState = "checking" | "ok" | "auth_required" | "unavailable";

export type Status = {
  llm_mode: "cli" | "api";
  pending_proposal_id: number | null;
  /** Cycle actif (réglages et plan), nul sans plan en cours. */
  cycle: Cycle | null;
  /** Objectifs à venir, du plus proche au plus lointain. */
  goals: Goal[];
  next_goal: Goal | null;
  /** Objectifs courus, du plus récent au plus ancien. */
  past_goals: Goal[];
  /** Dernier cycle terminé, seulement sans cycle actif : réglages repris par « Préparer le cycle suivant ». */
  last_cycle: Cycle | null;
  has_activities: boolean;
  history: HistoryState;
  /** Base de données indisponible (cloud injoignable, schéma trop récent) : message à afficher ; nul sinon. */
  storage?: StorageError | null;
};

export type StorageError = { code: string; detail: string };

/** État de la mise à jour (GET /api/update, présent seulement dans l'appli de bureau). */
export type UpdateView = {
  current: string;
  latest: string | null;
  available: boolean;
  state: "idle" | "checking" | "downloading" | "installing" | "failed";
  progress: number;
  error: string | null;
};

/** Mode LAN (GET/POST /api/lan, présent seulement dans l'appli de bureau). */
export type LanView = { enabled: boolean; has_pin: boolean; addresses: string[]; local: boolean };

/** Stockage des données (GET /api/storage) : jamais le jeton, seulement sa présence. */
export type StorageView = { mode: "local" | "turso"; turso_url: string | null; has_turso_token: boolean };

/** État de l'écran d'accueil (GET /api/setup/status, présent seulement dans l'appli de bureau). */
export type SetupStatus = {
  claude_cli: boolean;
  claude_auth: boolean;
  claude_step: "idle" | "installing" | "logging_in" | "failed";
  claude_error: string | null;
  garmin: Exclude<GarminState, "checking">;
  llm_mode: "cli" | "api";
};

/** Clé `localStorage` : l'utilisateur a passé l'étape Claude. */
const CLAUDE_SKIPPED_KEY = "coach.claudeSkipped";

export function claudeSkipped(): boolean {
  try {
    return localStorage.getItem(CLAUDE_SKIPPED_KEY) === "1";
  } catch {
    return false;
  }
}

export function skipClaude(): void {
  try {
    localStorage.setItem(CLAUDE_SKIPPED_KEY, "1");
  } catch {
    // stockage indisponible : le choix ne vaut que pour l'écran en cours
  }
}

/** La configuration est terminée : Garmin connecté, et Claude connecté, en mode clé API ou passé. */
export function setupDone(s: SetupStatus, claudeSkipped: boolean): boolean {
  return s.garmin === "ok" && (s.llm_mode === "api" || s.claude_auth || claudeSkipped);
}

export type SettingsView = {
  llm_mode: "cli" | "api";
  /** `null` : modèle par défaut (`default_model`). */
  anthropic_model: string | null;
  default_model: string;
  has_api_key: boolean;
};

/** FC repos retenue (GET/PUT /api/rest-hr) ; `manual` : saisie à la main, `auto_*` : calcul sur les nuits portées. */
export type RestHrView = {
  value: number | null;
  source: "manual" | "nights" | "last_good" | "garmin" | null;
  nights: number | null;
  manual: number | null;
  auto_value: number | null;
  auto_nights: number | null;
};
/** Réponse du PUT : `resent` séances renvoyées à la montre ; `applied` faux si aucun instantané (appliqué à la prochaine synchro). */
export type RestHrSaved = RestHrView & { resent: number; failed: number[]; applied: boolean };

/** Résultat d'une synchro (POST /api/sync). */
export type SyncResult = {
  new_activities: number;
  missed: number;
  proposal_id: number | null;
  resent: number;
  hr_rest: number | null;
  /** Faux : la synchro n'a rien changé de visible, les pages ne sont pas relues. */
  changed: boolean;
};

/** Journaux de diagnostic (GET/PUT /api/diagnostics) ; `can_open` : appli de bureau, depuis ce PC. */
export type DiagnosticsView = { trace_claude: boolean; trace_garmin: boolean; logs_dir: string; can_open: boolean };

export type LlmUsageRow = {
  created_at: string;
  kind: "generation" | "adjustment" | "race_advice";
  status: "ok" | "failed";
  attempts: number;
  cost_eur: number | null;
  input_tokens: number;
  output_tokens: number;
  duration_ms: number;
  mode: "cli" | "api" | null;
  model: string | null;
};

export type LlmUsageView = {
  /** `unpriced` : actions du mois au coût inconnu, absentes de `cost_eur`. */
  month: { generations: number; adjustments: number; cost_eur: number; unpriced: number };
  avg_generation_eur: number | null;
  recent: LlmUsageRow[];
};

export type SessionSpec = {
  week_index: number;
  order: number;
  suggested_day: Weekday;
  type: string;
  target_kind: "pace" | "hr";
  title: string;
  description: string;
  chaining_note?: string | null;
  sport?: "run" | "bike";
  steps: (Step | StepGroup)[];
};

export type Change = {
  op: "modify" | "add" | "remove";
  session_id: number | null;
  session: SessionSpec | null;
  reason: string;
};

export type Proposal = { id: number; created_at: string; analysis: string; changes: Change[] };

export type HrZone = "Z1" | "Z2" | "Z3" | "Z4" | "Z5";

export type AidStation = { km: number; name: string; kind: "eau" | "complet"; cutoff: string | null; stop_min: number };

export type RaceSettings = {
  start_time: string;
  /** null : recommandation selon la durée prévue (valeur effective dans `guide.nutrition`). */
  carbs_g_h: number | null;
  water_ml_h: number | null;
  carry_ml: number;
  aid_stations: AidStation[];
};

export type RaceSegment = {
  kind: "montée" | "plat" | "descente";
  start_km: number;
  end_km: number;
  eq_km: number;
  d_plus_m: number;
  d_minus_m: number;
  index: number;
  avg_grade_pct: number;
  time_s: number | null;
  pace_s_km: number | null;
  elapsed_s: number | null;
  clock: string | null;
  target_kind: "pace" | "hr";
  target_low: number | null;
  target_high: number | null;
  target_zone: HrZone | null;
};

export type Passage = { elapsed_s: number; clock: string; margin_min: number | null; status: "ok" | "serré" | "hors délai" | null };

export type AidPassage = { station: AidStation; passage: Passage };

export type NutritionLeg = {
  from_name: string;
  to_name: string;
  from_km: number;
  to_km: number;
  duration_s: number;
  carbs_g: number;
  water_ml: number;
  over_capacity: boolean;
};

export type RacePlan = {
  distance_km: number;
  eq_km: number;
  stops_s: number;
  target_time_s: number | null;
  reference_time_s: number | null;
  segments: RaceSegment[];
  aid_passages: AidPassage[];
  nutrition: NutritionLeg[];
  warnings: string[];
};

export type Phase = {
  name: "Départ" | "Installation" | "Cœur de course" | "Final";
  start_km: number;
  end_km: number;
  /** Route : fourchette d'allure (s/km). */
  pace_low_s_km: number | null;
  pace_high_s_km: number | null;
  /** Trail : zone FC et ses bornes (bpm). */
  hr_zone: HrZone | null;
  hr_low: number | null;
  hr_high: number | null;
  elapsed_end_s: number | null;
  clock_end: string | null;
  /** Montées et descentes notables, texte prêt à afficher. */
  terrain: string[];
  advice: string;
};

export type Split = { km: number; label: string; elapsed_s: number; clock: string };

export type Intake = { km: number; clock: string | null; what: string };

export type GuideNutrition = {
  carbs_g_h: number;
  water_ml_h: number;
  /** Glucides et eau tirés de la recommandation (aucun des deux saisi). */
  recommended: boolean;
  principle: string;
  intakes: Intake[];
};

export type MorningStep = { clock: string; label: string };

export type PrepBlock = { title: "La semaine d'avant" | "La veille" | "Le matin"; items: string[] };

export type RaceGuide = {
  band: "court" | "semi" | "marathon" | "ultra";
  reference_time_s: number | null;
  /** Route seulement. */
  avg_pace_s_km: number | null;
  phases: Phase[];
  splits: Split[];
  nutrition: GuideNutrition;
  morning: MorningStep[];
  preparation: PrepBlock[];
};

export type CoachAdvice = { tips: { title: string; text: string }[] };

export type RaceView = {
  goal_id: number;
  goal_type: "route" | "trail";
  race_date: string;
  settings: RaceSettings;
  basis_date: string;
  profile: [number, number][] | null;
  plan: RacePlan;
  workout_id: number | null;
  export_error: string | null;
  export_stale: boolean;
  target_time_s: number | null;
  target_source: "user" | "claude" | null;
  guide: RaceGuide;
  /** Conseils du coach (Claude), à la demande. */
  advice: CoachAdvice | null;
  advice_at: string | null;
  /** Course modifiée depuis les conseils : à redemander. */
  advice_stale: boolean;
  /** Date de la copie enregistrée pour le mobile. */
  updated_at: string | null;
};

export type GoalInput = {
  type: "route" | "trail";
  distance_km: number;
  d_plus_m: number;
  race_date: string;
  /** Réglages du plan : seulement pour le premier objectif (aucun cycle actif). */
  sessions_per_week?: number;
  target_time?: string;
  gpx?: File | null;
  available_days?: string[];
  long_run_day?: string;
  include_bike?: boolean;
  priority?: Priority;
  notes?: string;
};

/** Effet d'un changement d'objectif sur le plan : proposition d'ajustement à relire, ou plan à régénérer. */
/** `notice` : avertissement de bloc ou de courses rapprochées après un ajout ou une modification. */
export type PlanChange = {
  proposal_id: number | null;
  needs_generation: boolean;
  /** Le changement attend la mise à jour de l'entraînement (bandeau sur Objectifs et Ma semaine). */
  adjust_due?: boolean;
  notice?: string | null;
};
export type GoalChange = PlanChange & { goal: Goal };
/** Corps de PATCH /api/goals/{id} : seuls les champs modifiés. */
export type GoalUpdate = { race_date?: string; target_time?: string; priority?: Priority; notes?: string };

/** Générateur de parcours : miroirs de `coach/parcours/models.py` et de l'état d'une génération. */
export type LatLon = { lat: number; lon: number };
/** Côté où part une boucle (SO et O : notation française). */
export type Direction = "n" | "ne" | "e" | "se" | "s" | "so" | "o" | "no";
export type RouteRequest = {
  kind: "loop" | "a_to_b";
  start: LatLon;
  end?: LatLon | null;
  /** Boucle : 3 à 60 km ; A→B : `null`. */
  distance_km?: number | null;
  elevation: { mode: "target" | "flat" | "max"; d_plus_m?: number | null };
  terrain: { car_free: boolean; forest: boolean };
  count: number;
  /** Boucle : passer par un point d'intérêt ; ignoré en A→B. */
  pois: boolean;
  /** Points par lesquels passer, dans l'ordre de saisie (10 au plus). */
  via?: LatLon[];
  /** Boucle : côté où elle part ; ignoré en A→B. */
  direction?: Direction | null;
  /** Côte à monter en entier, du bas vers le haut ; compte comme un point de passage. */
  climb?: ClimbRef | null;
};
/** Côte désignée au serveur, qui la retrouve par ses bouts et sa longueur. */
export type ClimbRef = { bottom: LatLon; top: LatLon; length_m: number };
/** Côtes dont le bas est à `radius_km` au plus du centre (2 à 10). */
export type ClimbsRequest = { center: LatLon; radius_km: number };
export type Climb = {
  id: string;
  name: string;
  length_m: number;
  up_m: number;
  /** Pente moyenne et parts de 0 à 1. */
  grade: number;
  car_free_share: number;
  forest_share: number;
  /** Du bas au centre de la recherche, à vol d'oiseau. */
  distance_km: number;
  bottom: LatLon;
  top: LatLon;
  /** Points (lat, lon), du bas vers le haut. */
  geometry: [number, number][];
  profile: { km: number; ele_m: number }[];
};
export type ClimbsResult = { climbs: Climb[]; message: string | null };
/** Point d'intérêt vu en chemin ou objectif de la boucle. */
export type RoutePoi = { name: string; category: string; label: string; lat: number; lon: number; km: number; objective: boolean };
export type RouteProposal = {
  id: string;
  /** Nom par défaut du parcours (« Boucle 12,3 km · D+ 240 m »). */
  name: string;
  distance_km: number;
  d_plus_m: number;
  d_minus_m: number;
  /** Parts de 0 à 1. */
  car_free_share: number;
  reused_share: number;
  forest_share: number;
  /** Point d'intérêt visé par la boucle (nul en A→B ou sans objectif). */
  objective: RoutePoi | null;
  /** Points d'intérêt vus en chemin, objectif compris. */
  pois: RoutePoi[];
  water_share: number;
  park_share: number;
  /** Montées faites plusieurs fois (absent d'un résultat gardé d'une version précédente). */
  repeated_climbs?: { name: string; times: number }[];
  conforming: boolean;
  issues: string[];
  /** Points (lat, lon). */
  geometry: [number, number][];
  profile: { km: number; ele_m: number }[];
};
export type RouteResult = {
  proposals: RouteProposal[];
  message: string | null;
  /** Avis au-dessus des propositions (D+ hors d'atteinte, points d'intérêt) ; nul sinon. */
  notice: string | null;
  /** Distance à demander (km) quand celle de la demande ne permet pas de passer par tous les points. */
  min_distance_km?: number | null;
  /** Points ou côte trop loin du départ pour la distance demandée. */
  too_far?: boolean;
};
/** Recherche de parcours ou relevé de côtes, suivie de la même façon. */
export type JobState<R = RouteResult> = {
  id: string;
  kind?: "routes" | "climbs";
  status: "running" | "done" | "error" | "cancelled";
  stage: "zone" | "graphe" | "recherche" | "cotes" | null;
  /** Progression du téléchargement pendant l'étape « zone » (« Téléchargement des chemins (2/6) »). */
  detail: string | null;
  error: string | null;
  result: R | null;
  /** Couche des chemins disponible pour ce job (graphe construit, dernier job). */
  ways: boolean;
};
/** Classes de coût du générateur : miroir de `CostClass` (coach/parcours/osm.py). */
export type CostClass = "car_free" | "quasi_car_free" | "small_road" | "road" | "major_road" | "steps";
/** Tronçon du graphe du générateur (coach/parcours/ways.py). */
export type PathSection = {
  /** Points (lat, lon) simplifiés. */
  geometry: [number, number][];
  cls: CostClass;
  /** Part de 0 à 1. */
  forest_share: number;
  /** Dans la partie du graphe reliée au départ. */
  linked: boolean;
  oneway: boolean;
  no_waypoint: boolean;
};
export type WaysLayer = { sections: PathSection[] };
/** Réponse de GET …/ways : par tronçon [indice de classe, drapeaux (1 relié, 2 sens unique,
 * 4 sans point de passage), forêt en %, [lat0, lon0, Δlat1, Δlon1, …] en 1e-5 degré]. */
export type WaysPayload = { classes: CostClass[]; sections: [number, number, number, number[]][] };
export type Place = { name: string; lat: number; lon: number };

export type PackStatus = "installed" | "update" | "available" | "local" | "published";

export type PackView = {
  id: string;
  nom: string;
  bbox: [number, number, number, number] | null;
  centre: [number, number] | null;
  cote_km: number | null;
  taille: number;
  cree_le: string;
  status: PackStatus;
  refuse: boolean;
  installe: boolean; // faux pour un pack construit ici après « Vider le cache »
};

export type PackJob = {
  id: string;
  kind: "install" | "build";
  pack_nom: string;
  status: "running" | "done" | "error" | "cancelled";
  detail: string | null;
  error: string | null;
};

export type PacksPage = { packs: PackView[]; catalogue_at: string | null; job: PackJob | null };

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (method === "GET") return send<T>(method, path, body);
  try {
    return await send<T>(method, path, body);
  } finally {
    noteWrite(); // même en échec : l'écriture a pu être faite, en tout ou partie
  }
}

async function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  let payload: BodyInit | undefined;
  if (method !== "GET") headers["X-Coach"] = "1";
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  let res: Response;
  try {
    res = await fetch(`/api${path}`, { method, headers, body: payload, credentials: "same-origin" });
  } catch {
    throw new ApiError("network", "Impossible de joindre le serveur CoachCloclo", 0);
  }
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    const err = (data ?? {}) as { code?: string; detail?: unknown };
    throw new ApiError(err.code ?? `http_${res.status}`, err.detail ?? res.statusText, res.status);
  }
  return data as T;
}

const get = <T>(p: string) => request<T>("GET", p);
const put = <T>(p: string, b: unknown) => request<T>("PUT", p, b);
const patch = <T>(p: string, b: unknown) => request<T>("PATCH", p, b);
const del = <T>(p: string) => request<T>("DELETE", p);
const post = <T>(p: string, b?: unknown) => request<T>("POST", p, b ?? {});

const rawApi = {
  status: async (): Promise<Status> => {
    if (READONLY) return (await import("./turso")).status();
    return get<Status>("/status");
  },
  pin: (pin: string) => post<{ status: string }>("/auth/pin", { pin }),
  login: (email: string, password: string) =>
    post<{ status: "ok" | "needs_mfa"; login_id?: string }>("/garmin/login", { email, password }),
  mfa: (login_id: string, code: string) => post<{ status: string }>("/garmin/mfa", { login_id, code }),
  /** `null` sous `coach start` (pas d'appli de bureau : l'endpoint répond 404). */
  setupStatus: async (): Promise<SetupStatus | null> => {
    if (READONLY) return null;
    try {
      return await get<SetupStatus>("/setup/status");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },
  /** `null` sous `coach start` (pas d'appli de bureau : l'endpoint répond 404). */
  update: async (): Promise<UpdateView | null> => {
    if (READONLY) return null;
    try {
      return await get<UpdateView>("/update");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },
  /** `null` sous `coach start` (pas d'appli de bureau : l'endpoint répond 404). */
  lan: async (): Promise<LanView | null> => {
    if (READONLY) return null;
    try {
      return await get<LanView>("/lan");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },
  setLan: (enabled: boolean, pin?: string) => post<LanView>("/lan", pin === undefined ? { enabled } : { enabled, pin }),
  storage: () => get<StorageView>("/storage"),
  enableCloud: (url: string, token: string, replaceLocal: boolean) =>
    post<StorageView>("/storage/cloud", { url, token, replace_local: replaceLocal }),
  disableCloud: () => del<StorageView>("/storage/cloud"),
  wipeCloud: () => post<StorageView>("/storage/cloud/wipe"),
  checkUpdate: () => post<UpdateView>("/update/check"),
  installUpdate: () => post<{ status: string }>("/update/install"),
  version: () => get<{ version: string }>("/version"),
  installClaude: () => post<{ status: string }>("/setup/claude/install"),
  loginClaude: () => post<{ status: string }>("/setup/claude/login"),
  settings: () => get<SettingsView>("/settings"),
  saveSettings: (s: { llm_mode: "cli" | "api"; anthropic_api_key?: string; anthropic_model?: string }) =>
    request<SettingsView>("PUT", "/settings", s),
  llmUsage: () => get<LlmUsageView>("/llm-usage"),
  diagnostics: () => get<DiagnosticsView>("/diagnostics"),
  saveDiagnostics: (b: Partial<Pick<DiagnosticsView, "trace_claude" | "trace_garmin">>) =>
    put<DiagnosticsView>("/diagnostics", b),
  restHr: () => get<RestHrView>("/rest-hr"),
  saveRestHr: (manual: number | null) => put<RestHrSaved>("/rest-hr", { manual }),
  openLogs: () => post<{ status: string }>("/logs/open"),
  createGoal: (g: GoalInput) => {
    const f = new FormData();
    f.set("type", g.type);
    f.set("distance_km", String(g.distance_km));
    f.set("d_plus_m", String(g.d_plus_m));
    f.set("race_date", g.race_date);
    if (g.sessions_per_week != null) f.set("sessions_per_week", String(g.sessions_per_week));
    if (g.target_time) f.set("target_time", g.target_time);
    if (g.gpx) f.set("gpx", g.gpx);
    if (g.available_days) f.set("available_days", g.available_days.join(","));
    if (g.long_run_day) f.set("long_run_day", g.long_run_day);
    if (g.include_bike) f.set("include_bike", "true");
    if (g.priority) f.set("priority", g.priority);
    if (g.notes) f.set("notes", g.notes);
    return post<GoalChange>("/goals", f);
  },
  updateGoal: (goalId: number, body: GoalUpdate) => patch<GoalChange>(`/goals/${goalId}`, body),
  /** Retire (archive) un objectif ; même effet sur le plan qu'un ajout. */
  removeGoal: (goalId: number) => del<PlanChange>(`/goals/${goalId}`),
  updatePlanSettings: (body: PlanSettingsInput) =>
    patch<{ cycle: Cycle; proposal_id: number | null; regenerated: boolean }>("/cycle", body),
  /** Crée le cycle suivant (à générer) ; `body` surcharge les réglages repris du dernier cycle. */
  nextCycle: (body?: NextCycleInput) => post<Cycle>("/cycle/next", body),
  generate: () => post<{ summary: string; weeks: number }>("/cycle/generate"),
  accept: () => post<{ status: string }>("/cycle/accept"),
  plan: async (): Promise<Plan> => {
    if (READONLY) return (await import("./turso")).plan();
    return get<Plan>("/plan");
  },
  /** Lecture seule : copie enregistrée par le bureau, `null` s'il n'y en a pas. */
  racePlan: async (goalId: number): Promise<RaceView | null> => {
    if (READONLY) return (await import("./turso")).raceView(goalId);
    return get<RaceView>(`/goals/${goalId}/race-plan`);
  },
  saveRacePlan: (goalId: number, settings: RaceSettings) => put<RaceView>(`/goals/${goalId}/race-plan`, settings),
  refreshRacePlan: (goalId: number) => post<RaceView>(`/goals/${goalId}/race-plan/refresh`),
  reimportRacePlan: (goalId: number) => post<RaceView>(`/goals/${goalId}/race-plan/reimport`),
  exportRacePlan: (goalId: number) => post<RaceView>(`/goals/${goalId}/race-plan/export`),
  raceAdvice: (goalId: number) => post<RaceView>(`/goals/${goalId}/race-plan/advice`),
  exportCheck: (id: number, date: string) =>
    get<{ warnings: string[] }>(`/sessions/${id}/export-check?date=${encodeURIComponent(date)}`),
  exportSession: (id: number, date: string, lapManual = false) =>
    post<{ warnings: string[] }>(`/sessions/${id}/export`, { date, lap_manual: lapManual }),
  moveSession: (id: number, date: string) => post<{ warnings: string[] }>(`/sessions/${id}/move`, { date }),
  unschedule: (id: number) => post<{ status: string }>(`/sessions/${id}/unschedule`),
  retry: (id: number) => post<{ status: string }>(`/sessions/${id}/retry`),
  activities: async (week: number): Promise<Activity[]> => {
    if (READONLY) return (await import("./turso")).activities(week);
    return get<Activity[]>(`/activities?week=${week}`);
  },
  trailActivities: async (since: string): Promise<Activity[]> => {
    if (READONLY) return (await import("./turso")).trailActivities(since);
    return get<Activity[]>(`/activities/trail?since=${since}`);
  },
  zones: async (): Promise<Zones | null> => {
    if (READONLY) return (await import("./turso")).zones();
    return get<Zones | null>("/zones");
  },
  comparison: (sessionId: number) => get<Comparison>(`/sessions/${sessionId}/comparison`),
  freeActivities: (days: number, sport: "run" | "bike" = "run") =>
    get<Activity[]>(`/activities/free?days=${days}&sport=${sport}`),
  match: (activityId: number, sessionId: number | null) =>
    post<{ status: string }>(`/activities/${activityId}/match`, { session_id: sessionId }),
  /** État de la connexion Garmin (lent : le serveur construit un client). */
  garminState: async () => (await get<{ garmin: Exclude<GarminState, "checking"> }>("/garmin/state")).garmin,
  sync: () => post<SyncResult>("/sync"),
  /** Phase de la synchro en cours, `null` sinon. */
  syncPhase: async () => (await get<{ phase: "garmin" | "claude" | null }>("/sync/phase")).phase,
  pendingProposal: () => get<Proposal | null>("/proposals/pending"),
  acceptProposal: (id: number) => post<{ sync_error_ids: number[] }>(`/proposals/${id}/accept`),
  rejectProposal: (id: number) => post<{ status: string }>(`/proposals/${id}/reject`),
  statsActivities: async (): Promise<{ activities: StatActivity[] }> => {
    if (READONLY) return (await import("./turso")).statsActivities();
    return get<{ activities: StatActivity[] }>("/stats/activities");
  },
  statsRecords: async (): Promise<{ records: PersonalRecord[] }> => {
    if (READONLY) return (await import("./turso")).statsRecords();
    return get<{ records: PersonalRecord[] }>("/stats/records");
  },
  statsShoes: async (): Promise<{ shoes: Shoe[] }> => {
    if (READONLY) return (await import("./turso")).statsShoes();
    return get<{ shoes: Shoe[] }>("/stats/shoes");
  },
  hideShoeAlert: (uuid: string, level: 1 | 2) => post<Shoe>(`/shoes/${encodeURIComponent(uuid)}/hide`, { level }),
  saveRace: (activityId: number, race: Partial<RaceInfo>) => request<StatActivity>("PUT", `/races/${activityId}`, race),
  removeRace: (activityId: number) => del<{ status: string }>(`/races/${activityId}`),
  createEvent: (body: EventInput) => post<EventResult>("/cycle/events", body),
  requestAdjustment: () => post<{ proposal_id: number }>("/cycle/adjust"),
  /** Imprévus du cycle actif ; liste vide sans plan en cours. */
  events: async (): Promise<CoachEvent[]> => {
    if (READONLY) return (await import("./turso")).events();
    return get<CoachEvent[]>("/cycle/events");
  },
  deleteEvent: (id: number) => del<{ status: string }>(`/events/${id}`),
  resumeInjury: (id: number, date: string) => post<EventResult>(`/events/${id}/resume`, { date }),
  importHistory: () => post<{ status: string }>("/history/import"),
  parcoursStart: (req: RouteRequest) => post<{ id: string }>("/parcours/jobs", req),
  parcoursClimbs: (req: ClimbsRequest) => post<{ id: string }>("/parcours/climbs", req),
  parcoursState: <R = RouteResult>(id: string) => get<JobState<R>>(`/parcours/jobs/${encodeURIComponent(id)}`),
  parcoursWays: (id: string) => get<WaysPayload>(`/parcours/jobs/${encodeURIComponent(id)}/ways`),
  /** Adresse de téléchargement (lien simple, GET). */
  parcoursGpxUrl: (jobId: string, pid: string) =>
    `/api/parcours/jobs/${encodeURIComponent(jobId)}/proposals/${encodeURIComponent(pid)}.gpx`,
  parcoursSendToGarmin: (jobId: string, pid: string, name: string) =>
    post<{ course_id: number; points_sent: boolean }>(
      `/parcours/jobs/${encodeURIComponent(jobId)}/proposals/${encodeURIComponent(pid)}/garmin`,
      { name },
    ),
  parcoursClearCache: () => del<{ status: string }>("/parcours/cache"),
  parcoursGeocode: (q: string) => get<Place[]>(`/parcours/geocode?q=${encodeURIComponent(q)}`),
  packs: (refresh = false) => get<PacksPage>(`/parcours/packs${refresh ? "?refresh=1" : ""}`),
  packInstall: (id: string) => post<{ id: string }>(`/parcours/packs/${encodeURIComponent(id)}/install`),
  packRemove: (id: string, refuser = false) =>
    del<{ status: string }>(`/parcours/packs/${encodeURIComponent(id)}${refuser ? "?refuser=1" : ""}`),
  packBuild: (req: { nom: string; lat: number; lon: number; cote_km: number }) =>
    post<{ id: string }>("/parcours/packs/build", req),
  /** `null` quand aucune tâche n'existe (l'endpoint répond 404). */
  packJob: async (): Promise<PackJob | null> => {
    try {
      return await get<PackJob>("/parcours/packs/job");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },
  packCancel: () => del<{ status: string }>("/parcours/packs/job"),
  packProposal: (id: string) => get<{ url: string; toml: string }>(`/parcours/packs/${encodeURIComponent(id)}/proposal`),
};

/** Lectures servies par Turso et lectures sans objet (null) : tout le reste est refusé en lecture seule. */
const READONLY_OK = new Set<string>([
  "status", "plan", "racePlan", "events", "activities", "trailActivities", "zones", "statsActivities", "statsRecords", "statsShoes",
  "setupStatus", "update", "lan",
]);

function guarded<T extends object>(target: T): T {
  return new Proxy(target, {
    get(obj, key, recv) {
      const v = Reflect.get(obj, key, recv);
      if (typeof key !== "string" || typeof v !== "function" || READONLY_OK.has(key)) return v;
      return async () => {
        throw new ApiError("readonly", "Action indisponible en lecture seule");
      };
    },
  });
}

export const api: typeof rawApi = READONLY ? guarded(rawApi) : rawApi;
