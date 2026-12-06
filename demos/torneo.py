"""Torneos por consola (sin cámara): liga, llaves de eliminación y datos de ejemplo.

    python demos/torneo.py demo                                  # arma un torneo de ejemplo ya jugado
    python demos/torneo.py crear "Liga del barrio" futbol Ana    # el creador entra solo
    python demos/torneo.py unir 1 Beto                           # suma jugadores (ya registrados)
    python demos/torneo.py llaves 1                              # arma la llave de eliminación
    python demos/torneo.py liga 1                                # o el todos-contra-todos
    python demos/torneo.py ver 1                                 # tabla, calendario y llave
    python demos/torneo.py resultado 1 3 2-1                     # cruce 3 de la llave terminó 2-1
    python demos/torneo.py cerrar 1                              # fija al campeón

Después: python -m sportcam.viewer --db sportcam.db  ->  http://127.0.0.1:8000/torneo/1
"""
import argparse
import sys

import _comun  # deja listo el sys.path para importar sportcam

del _comun

from sportcam.sports import SPORTS
from sportcam.store import Store


def _need_player(store: Store, name: str) -> int:
    pid = store.find_player(name)
    if pid is None:
        sys.exit(f"'{name}' no está registrado. Registralo primero (demos/caras.py registrar).")
    return pid


def _name(store: Store, pid: int | None) -> str:
    return "por definir" if pid is None else store.get_player(pid)["name"]


def show(store: Store, tid: int) -> None:
    t = store.get_tournament(tid)
    if t is None:
        sys.exit(f"El torneo {tid} no existe.")
    print(f"== {t['name']} ({t['sport']}) · gana: {' > '.join(t['rank_by'])}"
          + (" · CERRADO" if t["closed_at"] else ""))
    for r in store.leaderboard(tid):
        print(f"  {r['position']}. {_name(store, r['player_id']):<14} PJ {r['matches']}  "
              f"G {r['wins']}  E {r['draws']}  P {r['losses']}  pts {r['points']}")
    for f in store.tournament_fixtures(tid):
        print(f"  ronda {f['round']}: {_name(store, f['a_id'])} vs {_name(store, f['b_id'])}  [{f['status']}]")
    for b in store.knockout_bracket(tid):
        print(f"  {b['round_name']:<17} cruce {b['id']}: {_name(store, b['a_id'])} vs "
              f"{_name(store, b['b_id'])}  [{b['status']}]")


def play_bracket(store: Store, bracket_id: int, goals_a: int, goals_b: int) -> None:
    """Juega un cruce de la llave cargando los goles a mano (plan B sin cámara)."""
    m = store.start_bracket_match(bracket_id, dorsal_a=1, dorsal_b=2)
    a, b = store.player_by_dorsal(m, 1), store.player_by_dorsal(m, 2)
    for pid, n in ((a, goals_a), (b, goals_b)):
        for _ in range(n):
            store.add_event(m, pid, "gol")
    if goals_a == goals_b:
        sys.exit("En eliminación no hay empate: cargá un resultado con ganador (ej. 2-1).")
    store.finish_match(m)


def demo(store: Store) -> None:
    ids = [store.add_player(n) for n in ("Ana", "Beto", "Cami", "Dani", "Eli")]
    t = store.create_tournament("Copa de ejemplo", "futbol", ids[0], rank_by=("wins", "gol"))
    for p in ids[1:]:
        store.join_tournament(t, p)
    store.schedule_knockout(t, seeds=ids)
    resultados = {1: (2, 1), 2: (0, 1), 3: (3, 0)}          # lado A, lado B
    for _ in range(4):                                      # juega lo que esté disponible
        for b in store.knockout_bracket(t):
            if b["status"] == "pendiente":
                play_bracket(store, b["id"], *resultados.get(b["round"], (1, 0)))
    print(f"Campeón: {_name(store, store.close_tournament(t))}")
    show(store, t)
    print("Miralo con: python -m sportcam.viewer")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--db", default="sportcam.db")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo")
    c = sub.add_parser("crear"); c.add_argument("nombre"); c.add_argument("deporte", choices=sorted(SPORTS))
    c.add_argument("creador"); c.add_argument("--regla", default="wins,gol", help="criterios separados por coma")
    u = sub.add_parser("unir"); u.add_argument("torneo", type=int); u.add_argument("jugador")
    for name in ("llaves", "liga", "ver", "cerrar"):
        sub.add_parser(name).add_argument("torneo", type=int)
    r = sub.add_parser("resultado"); r.add_argument("torneo", type=int)
    r.add_argument("cruce", type=int, help="id del cruce de la llave"); r.add_argument("marcador", help="ej. 2-1")
    args = ap.parse_args()
    store = Store(args.db)
    try:
        if args.cmd == "demo":
            return demo(store)
        if args.cmd == "crear":
            tid = store.create_tournament(args.nombre, args.deporte, _need_player(store, args.creador),
                                          tuple(x.strip() for x in args.regla.split(",")))
            print(f"Torneo {tid} creado.")
        elif args.cmd == "unir":
            store.join_tournament(args.torneo, _need_player(store, args.jugador))
            print(f"{args.jugador} se sumó al torneo {args.torneo}.")
        elif args.cmd == "llaves":
            print(f"Llave armada: {store.schedule_knockout(args.torneo)} partidos.")
        elif args.cmd == "liga":
            print(f"Calendario armado: {store.schedule_tournament(args.torneo)} partidos.")
        elif args.cmd == "resultado":
            try:
                ga, gb = (int(x) for x in args.marcador.split("-"))
            except ValueError:
                sys.exit("El marcador va como 2-1.")
            play_bracket(store, args.cruce, ga, gb)
        elif args.cmd == "cerrar":
            champion = store.close_tournament(args.torneo)
            print(f"Campeón: {_name(store, champion)}" if champion else "Torneo cerrado sin campeón.")
        if args.cmd != "crear":
            show(store, args.torneo)
    except ValueError as e:
        sys.exit(f"No se pudo: {e}")


if __name__ == "__main__":
    main()
