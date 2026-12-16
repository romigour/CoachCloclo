"""Modèles de requête et de résultat du générateur de parcours."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from coach.analysis.gpx import ProfilePoint
from coach.parcours.geo import haversine_m
from coach.parcours.orders import best_orders
from coach.services import CoachError

DISTANCE_MIN_KM = 3.0
DISTANCE_MAX_KM = 60.0
# Rapport entre la distance réelle d'un A→B et la distance à vol d'oiseau.
FACTEUR_DETOUR = 1.5
VIA_MAX = 10  # points de passage d'une demande


class JobCancelled(Exception):
    """La génération a été annulée par l'appelant (exception interne, non CoachError)."""


class ParcoursError(CoachError):
    """Erreur du générateur dont le message est destiné à l'utilisateur."""


class ZoneUnavailable(ParcoursError):
    """Données de la zone indisponibles (réseau ou service externe)."""


class LatLon(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class ElevationGoal(BaseModel):
    mode: Literal["target", "flat", "max"]
    d_plus_m: int | None = None

    @model_validator(mode="after")
    def _cible_requise(self):
        if self.mode == "target" and (self.d_plus_m is None or self.d_plus_m < 0):
            raise ValueError("Un dénivelé positif cible (≥ 0) est requis.")
        return self


class TerrainPrefs(BaseModel):
    car_free: bool = True
    forest: bool = False


RouteKind = Literal["loop", "a_to_b"]
Direction = Literal["n", "ne", "e", "se", "s", "so", "o", "no"]


def crow_tour_km(start: LatLon, via: list[LatLon], end: LatLon | None) -> float:
    """Plus court tour à vol d'oiseau du départ à l'arrivée (au départ si elle est nulle)
    par tous les points : aucun chemin ne peut faire moins."""
    places = [start, *via, end if end is not None else start]
    dist = {
        (i, j): haversine_m((a.lat, a.lon), (b.lat, b.lon))
        for i, a in enumerate(places)
        for j, b in enumerate(places)
    }
    last = 0 if end is None else len(places) - 1
    return best_orders(dist, 0, range(1, len(via) + 1), last)[0][0] / 1000


class RouteRequest(BaseModel):
    kind: RouteKind
    start: LatLon
    end: LatLon | None = None
    distance_km: float | None = None
    elevation: ElevationGoal = ElevationGoal(mode="flat")
    terrain: TerrainPrefs = TerrainPrefs()
    count: int = Field(default=5, ge=1, le=5)
    pois: bool = False  # boucle construite autour d'un point d'intérêt (ignoré en A→B)
    # Points imposés : toutes les propositions y passent, dans l'ordre le plus commode.
    via: list[LatLon] = Field(default=[], max_length=VIA_MAX)
    direction: Direction | None = None  # côté où part la boucle

    @model_validator(mode="after")
    def _coherence(self):
        if self.kind == "loop":
            d = self.distance_km
            if d is None or not DISTANCE_MIN_KM <= d <= DISTANCE_MAX_KM:
                raise ValueError(
                    f"La distance d'une boucle doit être comprise entre "
                    f"{DISTANCE_MIN_KM:g} et {DISTANCE_MAX_KM:g} km."
                )
        else:
            if self.end is None:
                raise ValueError("L'arrivée est requise pour un trajet A→B.")
            if self.direction is not None:
                raise ValueError("Une direction ne vaut que pour une boucle.")
            vol_oiseau_km = crow_tour_km(self.start, self.via, self.end)
            if vol_oiseau_km * FACTEUR_DETOUR > DISTANCE_MAX_KM:
                raise ValueError(
                    f"Le trajet est trop long : au plus {DISTANCE_MAX_KM:g} km "
                    f"estimés (distance à vol d'oiseau × {FACTEUR_DETOUR:g})."
                )
        return self


class BuildRequest(BaseModel):
    """Construction d'un pack de cartes sur ce poste : carré de `cote_km` centré sur (lat, lon)."""

    nom: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,39}$")
    lat: float = Field(ge=-85, le=85)
    lon: float = Field(ge=-180, le=180)
    cote_km: Literal[20, 30, 40, 60]


class RoutePoi(BaseModel):
    """Point d'intérêt vu sur une proposition."""

    name: str  # nom, ou libellé de la catégorie s'il n'en a pas
    category: str
    label: str  # libellé de la catégorie
    lat: float
    lon: float
    km: float  # position le long du parcours
    objective: bool


class RepeatedClimb(BaseModel):
    """Montée faite plusieurs fois sur une proposition."""

    name: str
    times: int


class RouteProposal(BaseModel):
    id: str
    name: str  # nom par défaut du parcours (celui de la trace GPX)
    distance_km: float
    d_plus_m: int
    d_minus_m: int
    car_free_share: float
    reused_share: float
    forest_share: float
    conforming: bool
    issues: list[str]
    geometry: list[tuple[float, float]]  # (lat, lon)
    profile: list[ProfilePoint]
    objective: RoutePoi | None = None
    pois: list[RoutePoi] = []  # objectif compris, dans l'ordre du parcours
    water_share: float = 0.0
    park_share: float = 0.0
    repeated_climbs: list[RepeatedClimb] = []
    # Mesures internes pour l'évaluation, hors de l'API.
    appeal: float = Field(default=0.0, exclude=True)
    zigzags_per_km: float = Field(default=0.0, exclude=True)


class RouteResult(BaseModel):
    proposals: list[RouteProposal]
    message: str | None = None
    notice: str | None = None  # remarque affichée avec les propositions (D+, points d'intérêt)
    # Distance trop courte pour les points de passage : celle qu'il faut au moins demander.
    min_distance_km: float | None = None
