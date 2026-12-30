"""Écriture sûre des fichiers de données."""

import os
import tempfile
import time
from pathlib import Path

REPLACE_TRIES = 5
REPLACE_WAIT_S = 0.05


def write_atomic(path: Path, data: bytes, *, durable: bool = False) -> None:
    """Écrit dans un fichier temporaire du même dossier puis renomme : jamais de fichier à moitié écrit.

    `durable` : attend que le contenu soit sur le disque avant de remplacer l'ancien (réglages : une
    coupure de courant ne doit pas laisser un fichier vide). Hors Windows, le fichier n'est lisible que par
    l'utilisateur (droits d'un fichier temporaire).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            if durable:
                f.flush()
                os.fsync(f.fileno())
        _replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _replace(tmp: str, path: Path) -> None:
    """Renomme ; sous Windows, un antivirus ou un lecteur peut tenir le fichier un instant."""
    for left in range(REPLACE_TRIES - 1, -1, -1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if left == 0:
                raise
            time.sleep(REPLACE_WAIT_S)
