"""Descarga el dataset abierto de Wyscout (Pappalardo et al., 2019) desde Figshare.

Uso (desde la raíz del proyecto):  python src/descargar_datos.py
Guarda los ficheros en data/raw/ y descomprime los eventos y partidos de LaLiga.
Los ficheros ya descargados se saltan, así que se puede volver a lanzar sin problema.

Fuente: https://doi.org/10.6084/m9.figshare.c.4415000 (licencia CC BY 4.0)
"""

import time
import urllib.request
import zipfile
from pathlib import Path

# Raíz del proyecto: este script está en src/, así que se sube un nivel.
RAIZ = Path(__file__).resolve().parents[1]
DESTINO = RAIZ / "data" / "raw"
BASE = "https://ndownloader.figshare.com/files/"

# Competiciones que se descomprimen de events.zip y matches.zip.
# Añadir "England", "Italy", "Germany" o "France" si hiciera falta compararlas.
PAISES = ["Spain"]

FICHEROS = {
    "events.zip": 14464685,
    "matches.zip": 14464622,
    "players.json": 15073721,
    "teams.json": 15073697,
    "coaches.json": 15073868,
    "competitions.json": 15073685,
    "playerank.json": 16972010,
    "eventid2name.csv": 21385245,
    "tags2name.csv": 21385239,
}


def descargar(nombre, id_fichero, intentos=5):
    ruta = DESTINO / nombre
    if ruta.exists() and ruta.stat().st_size > 0:
        print(f"  {nombre}: ya existe, se salta")
        return ruta
    temporal = ruta.with_suffix(ruta.suffix + ".part")
    for intento in range(1, intentos + 1):
        try:
            print(f"  {nombre}: descargando (intento {intento})...")
            urllib.request.urlretrieve(BASE + str(id_fichero), temporal)
            temporal.rename(ruta)
            print(f"  {nombre}: {ruta.stat().st_size / 1e6:.1f} MB")
            return ruta
        except Exception as error:
            print(f"  {nombre}: fallo ({error})")
            time.sleep(5 * intento)
    raise RuntimeError(f"No se pudo descargar {nombre}")


def main():
    DESTINO.mkdir(parents=True, exist_ok=True)
    print(f"Descargando en {DESTINO}")
    for nombre, id_fichero in FICHEROS.items():
        ruta = descargar(nombre, id_fichero)
        if ruta.suffix == ".zip":
            with zipfile.ZipFile(ruta) as z:
                for interno in z.namelist():
                    if not any(p in interno for p in PAISES):
                        continue
                    if (DESTINO / interno).exists():
                        print(f"  {interno}: ya descomprimido, se salta")
                        continue
                    z.extract(interno, DESTINO)
                    print(f"  {interno}: descomprimido")
    print("Listo.")


if __name__ == "__main__":
    main()