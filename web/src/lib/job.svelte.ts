// Tâche du générateur suivie par la page Parcours : lancée, lue chaque seconde, reprise au retour sur la page.
import { api, ApiError, type JobState } from "./api";

type Options<Req, Res> = {
  /** Préfixe des clés `sessionStorage` : « parcours » → `parcours.job` et `parcours.request`. */
  key: string;
  start: (req: Req) => Promise<{ id: string }>;
  /** Tâche finie : réussie, en échec ou annulée. */
  ondone?: (job: JobState<Res>) => void;
};

const PERIOD_MS = 1000;
const RETRIES = 2;
/** Panne passagère (réseau coupé, erreur serveur) : la lecture suivante a des chances de réussir. */
const transient = (e: unknown) => e instanceof ApiError && (e.status === 0 || e.status >= 500);
const unknownJob = (e: unknown) => e instanceof ApiError && e.status === 404;

export class JobTracker<Req, Res> {
  job = $state.raw<JobState<Res> | null>(null);
  /** Demande de la tâche suivie. */
  request = $state.raw<Req | null>(null);
  error = $state.raw<unknown>(null);
  #starting = $state(false);

  #opts: Options<Req, Res>;
  #timer: ReturnType<typeof setTimeout> | undefined;
  /** Numéro de la tâche suivie : la réponse d'une tâche plus ancienne est ignorée. */
  #current = 0;
  #destroyed = false;

  constructor(opts: Options<Req, Res>) {
    this.#opts = opts;
  }

  get running(): boolean {
    return this.#starting || this.job?.status === "running";
  }

  async launch(req: Req): Promise<void> {
    const mine = ++this.#current;
    clearTimeout(this.#timer);
    this.error = null;
    this.job = null;
    this.request = req;
    this.#starting = true;
    try {
      const { id } = await this.#opts.start(req);
      if (mine === this.#current) this.#remember(id, req); // même page fermée : le retour la reprendra
      if (this.#stale(mine)) return;
      await this.#poll(id, mine); // « starting » reste vrai jusqu'à la première réponse : la progression reste affichée
    } catch (e) {
      if (!this.#stale(mine)) this.error = e;
    } finally {
      if (mine === this.#current) this.#starting = false;
    }
  }

  /** Reprend la tâche gardée le temps de l'onglet ; oubliée sans message si le serveur ne la connaît plus. */
  resume(): void {
    const id = this.#read("job");
    if (!id) return;
    try {
      this.request = JSON.parse(this.#read("request") ?? "null");
    } catch {
      this.request = null;
    }
    void this.#poll(id, ++this.#current, 0, true);
  }

  destroy(): void {
    this.#destroyed = true;
    clearTimeout(this.#timer);
  }

  #stale(mine: number): boolean {
    return mine !== this.#current || this.#destroyed;
  }

  async #poll(id: string, mine: number, failures = 0, resumed = false): Promise<void> {
    try {
      const next = await api.parcoursState<Res>(id);
      if (this.#stale(mine)) return;
      this.job = next;
      if (next.status === "running") this.#timer = setTimeout(() => this.#poll(id, mine), PERIOD_MS);
      else this.#opts.ondone?.(next);
    } catch (e) {
      if (this.#stale(mine)) return;
      if (transient(e) && failures < RETRIES) {
        this.#timer = setTimeout(() => this.#poll(id, mine, failures + 1, resumed), PERIOD_MS);
        return;
      }
      // tâche introuvable ou panne qui dure : le suivi s'arrête, les boutons reviennent
      this.job = null;
      if (unknownJob(e)) this.#forget();
      if (resumed && unknownJob(e)) return; // application relancée depuis : rien à reprendre
      this.error = e;
    }
  }

  #read(name: "job" | "request"): string | null {
    try {
      return sessionStorage.getItem(`${this.#opts.key}.${name}`);
    } catch {
      return null;
    }
  }

  #remember(id: string, req: Req) {
    try {
      sessionStorage.setItem(`${this.#opts.key}.job`, id);
      sessionStorage.setItem(`${this.#opts.key}.request`, JSON.stringify(req));
    } catch {
      // stockage indisponible : le suivi ne survivra pas à un changement de page
    }
  }

  #forget() {
    try {
      sessionStorage.removeItem(`${this.#opts.key}.job`);
      sessionStorage.removeItem(`${this.#opts.key}.request`);
    } catch {
      // rien à oublier
    }
  }
}
