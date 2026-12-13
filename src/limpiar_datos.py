"""Limpia el dataset de Wyscout y deja solo LaLiga 2017/18, en tablas listas para analizar.

Uso (desde la raíz del proyecto):  python src/limpiar_datos.py
Lee data/raw/ (ver src/descargar_datos.py) y escribe data/processed/.
Requisitos: pandas y pyarrow  ->  pip install pandas pyarrow

Qué hace:
- Filtra todo a LaLiga 2017/18 (competición 795). Jugadores, equipos, entrenadores y
  PlayeRank vienen mezclados con otras ligas y torneos.
- Filtra los jugadores por haber jugado en LaLiga, NO por su currentTeamId: ese campo
  refleja el equipo en el momento de publicar los datos, no el de la temporada.
- Asigna a cada jugador el equipo de cada partido (hay jugadores que cambian de equipo
  en enero).
- Corrige nombres con acentos guardados como texto escapado ("Konat\\u00e9" -> "Konaté").
- Calcula los minutos de cada jugador en cada partido a partir de alineaciones, cambios
  y tarjetas rojas (sin tiempo añadido: cada partido cuenta como 90 minutos).
- Completa los partidos sin entrenador cuando el partido anterior y el siguiente del
  mismo equipo tienen el mismo entrenador; el resto queda como desconocido.
- Aplana los eventos: coordenadas en columnas, nombres de evento y etiquetas traducidos.

Coordenadas de los eventos: de 0 a 100 en cada eje, como porcentaje del campo, siempre
desde el punto de vista del equipo que realiza la acción (ataca hacia x = 100).
"""

import json
import re
from pathlib import Path

import pandas as pd

# Raíz del proyecto: este script está en src/, así que se sube un nivel.
RAIZ = Path(__file__).resolve().parents[1]
BASE = RAIZ / "data"
RAW = BASE / "raw"
OUT = BASE / "processed"

COMPETICION = 795  # LaLiga
DURACION = 90


def cargar(nombre):
    with open(RAW / nombre, encoding="utf-8") as f:
        return json.load(f)


ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")


def arreglar_texto(valor):
    """Convierte '\\u00e9' escrito como texto en 'é'."""
    if isinstance(valor, str):
        return ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), valor)
    return valor


def numero(valor):
    """Los goles y tarjetas vienen como texto ('0', '1', 'null')."""
    try:
        return int(valor)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- partidos y equipos

def limpiar_partidos(partidos, equipos, entrenadores):
    filas = []
    for p in partidos:
        for t in p["teamsData"].values():
            filas.append({
                "matchId": p["wyId"],
                "fecha": pd.to_datetime(p["dateutc"]),
                "jornada": p["gameweek"],
                "teamId": int(t["teamId"]),
                "lado": t["side"],
                "goles": t["score"],
                "goles_descanso": t["scoreHT"],
                "coachId": t["coachId"] or None,
            })
    df = pd.DataFrame(filas).sort_values(["teamId", "fecha"]).reset_index(drop=True)

    # Entrenador desconocido (coachId 0): se completa si el partido anterior y el
    # siguiente del mismo equipo tienen el mismo entrenador.
    df["entrenador_imputado"] = False
    for team_id, grupo in df.groupby("teamId"):
        anterior = grupo["coachId"].ffill()
        siguiente = grupo["coachId"].bfill()
        rellenar = grupo["coachId"].isna() & (anterior == siguiente)
        df.loc[rellenar[rellenar].index, "coachId"] = anterior[rellenar]
        df.loc[rellenar[rellenar].index, "entrenador_imputado"] = True
    df["coachId"] = df["coachId"].astype("Int64")

    rival = df[["matchId", "teamId", "goles"]].rename(
        columns={"teamId": "rivalId", "goles": "goles_rival"})
    df = df.merge(rival, on="matchId")
    df = df[df["teamId"] != df["rivalId"]]
    df["resultado"] = (df["goles"] - df["goles_rival"]).map(
        lambda d: "victoria" if d > 0 else ("empate" if d == 0 else "derrota"))

    nombres = {e["wyId"]: arreglar_texto(e["name"]) for e in equipos}
    df["equipo"] = df["teamId"].map(nombres)
    df["rival"] = df["rivalId"].map(nombres)
    df["entrenador"] = df["coachId"].map(
        {c["wyId"]: arreglar_texto(c["shortName"]) for c in entrenadores})
    columnas = ["matchId", "fecha", "jornada", "teamId", "equipo", "lado", "rivalId", "rival",
                "goles", "goles_rival", "resultado", "goles_descanso", "coachId",
                "entrenador", "entrenador_imputado"]
    return df[columnas].sort_values(["fecha", "matchId", "lado"]).reset_index(drop=True)


def limpiar_equipos(equipos, ids):
    df = pd.DataFrame([{
        "teamId": e["wyId"],
        "equipo": arreglar_texto(e["name"]),
        "nombre_oficial": arreglar_texto(e["officialName"]),
        "ciudad": arreglar_texto(e["city"]),
    } for e in equipos if e["wyId"] in ids])
    return df.sort_values("equipo").reset_index(drop=True)


# ---------------------------------------------------------------- participaciones

def limpiar_participaciones(partidos, playerank):
    filas = []
    for p in partidos:
        for t in p["teamsData"].values():
            f = t["formation"]
            cambios = f["substitutions"] if isinstance(f["substitutions"], list) else []
            salida = {c["playerOut"]: c["minute"] for c in cambios}
            entrada = {c["playerIn"]: c["minute"] for c in cambios}
            for titular, lista in ((True, f["lineup"]), (False, f["bench"] or [])):
                for j in lista:
                    pid = j["playerId"]
                    if not titular and pid not in entrada:
                        continue  # suplente que no jugó
                    desde = 0 if titular else min(entrada[pid], DURACION)
                    hasta = min(salida.get(pid, DURACION), DURACION)
                    roja = numero(j["redCards"])
                    if roja:
                        hasta = min(hasta, roja)
                    filas.append({
                        "matchId": p["wyId"],
                        "playerId": pid,
                        "teamId": int(t["teamId"]),
                        "titular": titular,
                        "minuto_entrada": desde,
                        "minuto_salida": hasta,
                        "minutos": max(hasta - desde, 0),
                        "goles": numero(j["goals"]),
                        "goles_en_propia": numero(j["ownGoals"]),
                        "amarillas": 1 if numero(j["yellowCards"]) else 0,
                        "roja": bool(roja),
                    })
    df = pd.DataFrame(filas)

    pr = pd.DataFrame(playerank)[["matchId", "playerId", "playerankScore", "roleCluster"]]
    df = df.merge(pr, on=["matchId", "playerId"], how="left")
    return df.rename(columns={"playerankScore": "playerank", "roleCluster": "rol_playerank"})


def limpiar_jugadores(jugadores, participaciones, equipos_df):
    minutos = participaciones.groupby("playerId").agg(
        partidos=("matchId", "nunique"), minutos=("minutos", "sum"))
    equipos = (participaciones.merge(equipos_df[["teamId", "equipo"]], on="teamId")
               .groupby("playerId")["equipo"]
               .agg(lambda s: " / ".join(dict.fromkeys(s))))
    filas = []
    for j in jugadores:
        if j["wyId"] not in minutos.index:
            continue
        filas.append({
            "playerId": j["wyId"],
            "nombre": arreglar_texto(j["shortName"]),
            "nombre_completo": " ".join(
                arreglar_texto(x) for x in (j["firstName"], j["middleName"], j["lastName"]) if x),
            "posicion_general": j["role"]["name"],
            "pie": j["foot"] or None,
            "fecha_nacimiento": j["birthDate"],
            "altura_cm": j["height"] or None,
            "peso_kg": j["weight"] or None,
            "pais": arreglar_texto(j["passportArea"]["name"]),
        })
    df = pd.DataFrame(filas).set_index("playerId")
    df = df.join(minutos).join(equipos.rename("equipos_temporada"))
    return df.reset_index().sort_values("nombre").reset_index(drop=True)


def limpiar_entrenadores(entrenadores, partidos_df):
    resumen = (partidos_df.dropna(subset=["coachId"])
               .groupby(["coachId", "equipo"])
               .agg(partidos=("matchId", "count"), primer_partido=("fecha", "min"),
                    ultimo_partido=("fecha", "max"))
               .reset_index())
    nombres = {c["wyId"]: arreglar_texto(c["shortName"]) for c in entrenadores}
    resumen["entrenador"] = resumen["coachId"].map(nombres)
    return resumen[["coachId", "entrenador", "equipo", "partidos", "primer_partido",
                    "ultimo_partido"]].sort_values(["equipo", "primer_partido"])


# ---------------------------------------------------------------- eventos

def limpiar_eventos(eventos, etiquetas):
    nombres_tag = dict(zip(etiquetas["Tag"], etiquetas["Label"]))
    filas = []
    for e in eventos:
        pos = e["positions"]
        tags = [t["id"] for t in e["tags"]]
        filas.append({
            "id": e["id"],
            "matchId": e["matchId"],
            "periodo": e["matchPeriod"],
            "segundo": e["eventSec"],
            "teamId": e["teamId"],
            "playerId": e["playerId"] or None,
            "eventId": e["eventId"],
            "evento": e["eventName"],
            "subEventId": e["subEventId"] or None,
            "subevento": e["subEventName"] or None,
            "x": pos[0]["x"] if pos else None,
            "y": pos[0]["y"] if pos else None,
            "x_fin": pos[1]["x"] if len(pos) > 1 else None,
            "y_fin": pos[1]["y"] if len(pos) > 1 else None,
            "tag_ids": tags,
            "etiquetas": ", ".join(nombres_tag.get(t, str(t)) for t in tags),
            # Etiquetas más usadas, como columnas para filtrar rápido
            "precisa": 1801 in tags,
            "imprecisa": 1802 in tags,
            "pase_clave": 302 in tags,
            "asistencia": 301 in tags,
            "gol": 101 in tags,
        })
    df = pd.DataFrame(filas)
    df["playerId"] = df["playerId"].astype("Int64")
    df["subEventId"] = df["subEventId"].astype("Int64")
    return df.sort_values(["matchId", "periodo", "segundo"]).reset_index(drop=True)


# ---------------------------------------------------------------- principal

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    print("Cargando datos originales...")
    partidos = [p for p in cargar("matches_Spain.json") if p["competitionId"] == COMPETICION]
    ids_partidos = {p["wyId"] for p in partidos}
    ids_equipos = {int(k) for p in partidos for k in p["teamsData"]}
    equipos = cargar("teams.json")
    entrenadores = cargar("coaches.json")
    playerank = [r for r in cargar("playerank.json") if r["matchId"] in ids_partidos]

    print("Limpiando partidos, equipos y participaciones...")
    partidos_df = limpiar_partidos(partidos, equipos, entrenadores)
    equipos_df = limpiar_equipos(equipos, ids_equipos)
    part_df = limpiar_participaciones(partidos, playerank)
    jugadores_df = limpiar_jugadores(cargar("players.json"), part_df, equipos_df)
    entrenadores_df = limpiar_entrenadores(entrenadores, partidos_df)

    print("Limpiando eventos (tarda un poco)...")
    eventos = [e for e in cargar("events_Spain.json") if e["matchId"] in ids_partidos]
    etiquetas = pd.read_csv(RAW / "tags2name.csv")
    eventos_df = limpiar_eventos(eventos, etiquetas)
    del eventos

    print("Guardando en data/processed/...")
    partidos_df.to_csv(OUT / "partidos.csv", index=False)
    equipos_df.to_csv(OUT / "equipos.csv", index=False)
    part_df.to_csv(OUT / "participaciones.csv", index=False)
    jugadores_df.to_csv(OUT / "jugadores.csv", index=False)
    entrenadores_df.to_csv(OUT / "entrenadores.csv", index=False)
    eventos_df.to_parquet(OUT / "eventos.parquet", index=False)

    sin_entrenador = partidos_df["coachId"].isna().sum()
    print(f"""
Resumen LaLiga 2017/18
  Partidos:            {partidos_df['matchId'].nunique()}
  Equipos:             {len(equipos_df)}
  Jugadores que jugaron: {len(jugadores_df)}
  Participaciones:     {len(part_df)} (sin PlayeRank: {part_df['playerank'].isna().sum()})
  Entrenadores:        {entrenadores_df['coachId'].nunique()}
  Partidos de equipo sin entrenador: {sin_entrenador} (completados: {partidos_df['entrenador_imputado'].sum()})
  Eventos:             {len(eventos_df)} (sin jugador: {eventos_df['playerId'].isna().sum()})
Listo.""")


if __name__ == "__main__":
    main()