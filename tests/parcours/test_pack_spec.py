from pathlib import Path

import pytest

from coach.parcours.pack_spec import PackSpec, check_spec, load_spec
from coach.parcours.packs import PackInfo, pack_bbox, spec_toml

NANCY = (48.6921, 6.1844, 15)


def _ecrire(tmp_path, texte, nom="epinal.toml"):
    p = tmp_path / nom
    p.write_text(texte, encoding="utf-8")
    return p


def _catalogue_nancy():
    return [PackInfo("nancy-2026-12", "Nancy", pack_bbox(*NANCY), "nancy-2026-12.zip", 1, "0" * 64, "2026-12-01")]


def test_load_spec_roundtrip(tmp_path):
    p = _ecrire(tmp_path, spec_toml("epinal", 48.1724, 6.4496, 15))
    assert load_spec(p) == PackSpec("epinal", 48.1724, 6.4496, 15)


@pytest.mark.parametrize("texte", [
    'nom = "epinal"\nrayon_km = 15\n',
    'nom = "epinal"\ncentre = [48.1, 6.4]\nrayon_km = 15\nautre = 1\n',
    'nom = "epinal"\ncentre = [48.1]\nrayon_km = 15\n',
    'nom = "epinal"\ncentre = [48.1, 6.4]\nrayon_km = 0\n',
    'nom = "epinal"\ncentre = [48.1, 6.4]\nrayon_km = 80\n',
    'nom = "Épinal"\ncentre = [48.1, 6.4]\nrayon_km = 15\n',
])
def test_load_spec_rejects(tmp_path, texte):
    with pytest.raises(ValueError):
        load_spec(_ecrire(tmp_path, texte))


def test_check_spec_name_must_match_file(tmp_path):
    spec = PackSpec("metz", 49.1, 6.17, 15)
    assert check_spec(spec, tmp_path / "epinal.toml", []) != []


def test_check_spec_overlap_other_pack(tmp_path):
    lat, lon, _ = NANCY
    spec = PackSpec("toul", lat + 0.09, lon, 15)  # ~10 km au nord
    problemes = check_spec(spec, tmp_path / "toul.toml", _catalogue_nancy())
    assert len(problemes) == 1 and "Nancy" in problemes[0]
    maj = PackSpec("nancy", lat + 0.09, lon, 15)
    assert check_spec(maj, tmp_path / "nancy.toml", _catalogue_nancy()) == []


def test_depot_nancy_toml_valide():
    from pathlib import Path

    p = Path(__file__).parents[2] / "cartes" / "packs" / "nancy.toml"
    assert load_spec(p) == PackSpec("nancy", *NANCY)
    assert check_spec(load_spec(p), p, []) == []


def test_brest_spec_is_valid():
    spec = load_spec(Path("cartes/packs/brest.toml"))
    assert (spec.nom, spec.rayon_km) == ("brest", 30)
    # Catalogue publié actuel (Brest et Nancy) : republier Brest est une mise à jour.
    nancy = load_spec(Path("cartes/packs/nancy.toml"))
    publie = [
        PackInfo("brest-2026-12", "Brest", pack_bbox(spec.lat, spec.lon, spec.rayon_km),
                 "brest-2026-12.zip", 1, "0" * 64, "2026-12-01"),
        PackInfo("nancy-2026-12", "Nancy", pack_bbox(nancy.lat, nancy.lon, nancy.rayon_km),
                 "nancy-2026-12.zip", 1, "0" * 64, "2026-12-01"),
    ]
    assert check_spec(spec, Path("cartes/packs/brest.toml"), publie) == []
