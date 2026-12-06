import pytest

from sportcam import scoring
from sportcam.fixtures import knockout_bracket, round_name
from sportcam.store import Store


@pytest.fixture
def db():
    s = Store(":memory:")
    yield s
    s.close()


def _torneo(db, n, sport="futbol"):
    ids = [db.add_player(f"J{i}") for i in range(1, n + 1)]
    t = db.create_tournament("Copa", sport, ids[0], rank_by=("wins",))
    for p in ids[1:]:
        db.join_tournament(t, p)
    return t, ids


def _jugar(db, br, ganador_side):
    """Juega un cruce: el lado `ganador_side` mete un gol."""
    m = db.start_bracket_match(br["id"], dorsal_a=1, dorsal_b=2)
    quien = db.player_by_dorsal(m, 1 if ganador_side == "A" else 2)
    db.add_event(m, quien, "gol")
    db.finish_match(m)
    return m


def test_estructura_pura_de_la_llave():
    r = knockout_bracket([1, 2, 3, 4, 5, 6, 7, 8])
    assert [len(x) for x in r] == [4, 2, 1]
    assert r[0][0] == (1, 8) and r[1] == [(None, None)] * 2
    assert [round_name(i, 3) for i in (1, 2, 3)] == ["Cuartos de final", "Semifinal", "Final"]


def test_llave_de_4_avanza_hasta_el_campeon(db):
    t, ids = _torneo(db, 4)
    assert db.schedule_knockout(t) == 3
    ronda1 = [b for b in db.knockout_bracket(t) if b["round"] == 1]
    assert [b["status"] for b in ronda1] == ["pendiente", "pendiente"]
    final = db.knockout_bracket(t)[-1]
    assert final["status"] == "esperando" and final["round_name"] == "Final"
    with pytest.raises(ValueError):
        db.start_bracket_match(final["id"])                  # todavía no se conocen los dos

    _jugar(db, ronda1[0], "A")                               # 1 vs 4 -> gana 1
    _jugar(db, ronda1[1], "B")                               # 2 vs 3 -> gana 3
    final = db.knockout_bracket(t)[-1]
    assert (final["a_id"], final["b_id"]) == (ids[0], ids[2]) and final["status"] == "pendiente"
    _jugar(db, final, "B")
    assert db.close_tournament(t) == ids[2]
    assert db.get_tournament(t)["champion_id"] == ids[2]
    assert db.player_stats(ids[2])["tournaments_won"] == 1


def test_byes_pasan_solos(db):
    t, ids = _torneo(db, 5)
    assert db.schedule_knockout(t) == 4
    br = db.knockout_bracket(t)
    libres = [b for b in br if b["status"] == "libre"]
    assert len(libres) == 3 and all(b["winner_id"] == b["a_id"] for b in libres)
    assert {b["winner_id"] for b in libres} == {ids[0], ids[1], ids[2]}   # los mejores sembrados
    with pytest.raises(ValueError):
        db.start_bracket_match(libres[0]["id"])
    # semifinal 1: el 1 ya espera al ganador de 4 vs 5
    semi = next(b for b in br if b["round"] == 2 and b["slot"] == 0)
    assert semi["a_id"] == ids[0] and semi["status"] == "esperando"


def test_seeds_personalizados_y_validacion(db):
    t, ids = _torneo(db, 4)
    with pytest.raises(ValueError):
        db.schedule_knockout(t, seeds=[ids[0], ids[1]])
    db.schedule_knockout(t, seeds=list(reversed(ids)))
    primero = db.knockout_bracket(t)[0]
    assert (primero["a_id"], primero["b_id"]) == (ids[3], ids[0])
    with pytest.raises(ValueError):
        db.schedule_knockout(t)                              # no se duplica


def test_en_eliminacion_no_hay_empate(db):
    t, ids = _torneo(db, 2)
    db.schedule_knockout(t)
    m = db.start_bracket_match(db.knockout_bracket(t)[0]["id"])
    with pytest.raises(ValueError, match="empate"):
        db.finish_match(m)                                   # 0-0 sin ganador
    assert db.finish_match(m, winner_side="B") == "B"        # se define por penales, etc.
    assert db.knockout_bracket(t)[0]["winner_id"] == ids[1]
    assert db.close_tournament(t) == ids[1]


def test_cerrar_sin_final_jugada_no_da_campeon(db):
    t, _ = _torneo(db, 4)
    db.schedule_knockout(t)
    assert db.close_tournament(t) is None


def test_no_se_mezcla_con_liga(db):
    t, _ = _torneo(db, 3)
    db.schedule_tournament(t)
    with pytest.raises(ValueError):
        db.schedule_knockout(t)


# ----------------------------------------------------------------- pádel con sets
@pytest.mark.parametrize("a,b,ok", [(6, 0, True), (6, 4, True), (4, 6, True), (7, 5, True), (7, 6, True),
                                    (6, 5, False), (7, 4, False), (5, 3, False), (8, 6, False),
                                    (-1, 6, False)])
def test_sets_validos(a, b, ok):
    assert scoring.valid_set(a, b) is ok


def test_padel_gana_por_sets(db):
    a, b = db.add_player("Ana"), db.add_player("Beto")
    m = db.create_match("padel")
    db.add_match_player(m, a, "A", 1); db.add_match_player(m, b, "B", 2)
    with pytest.raises(ValueError, match="no es un set válido"):
        db.record_set(m, 6, 5)
    assert db.record_set(m, 6, 4) == 1
    assert db.record_set(m, 5, 7) == 2
    with pytest.raises(ValueError, match="faltan sets"):
        db.finish_match(m)                                   # 1-1
    assert db.record_set(m, 7, 6) == 3
    with pytest.raises(ValueError, match="ya está definido"):
        db.record_set(m, 6, 0)
    assert db.finish_match(m) == "A"
    s = db.match_summary(m)
    assert s["sets"] == [(6, 4), (5, 7), (7, 6)] and s["winner"] == "A"


def test_sets_contradictorios_y_otro_deporte(db):
    a, b = db.add_player("Ana"), db.add_player("Beto")
    m = db.create_match("padel")
    db.add_match_player(m, a, "A"); db.add_match_player(m, b, "B")
    db.record_set(m, 6, 1); db.record_set(m, 6, 2)
    with pytest.raises(ValueError, match="sets dan"):
        db.finish_match(m, winner_side="B")
    f = db.create_match("futbol")
    with pytest.raises(ValueError, match="pádel"):
        db.record_set(f, 6, 0)


def test_padel_sin_sets_sigue_como_antes(db):
    a, b = db.add_player("Ana"), db.add_player("Beto")
    m = db.create_match("padel")
    db.add_match_player(m, a, "A"); db.add_match_player(m, b, "B")
    db.add_event(m, b, "punto")
    assert db.finish_match(m) == "B"
    assert db.match_summary(m)["sets"] == []


# ------------------------------------------------ campeón en torneos por equipos
def test_campeon_por_equipos(db):
    a, b, c, d = (db.add_player(n) for n in "ABCD")
    t = db.create_tournament("Copa equipos", "futbol", a)
    rojos = db.create_team(t, "Rojos", [a, b])
    azules = db.create_team(t, "Azules", [c, d])
    db.schedule_teams(t)
    m = db.start_team_fixture(db.team_fixtures(t)[0]["id"], dorsals={a: 1, b: 2, c: 3, d: 4})
    db.add_event(m, c, "gol")
    db.finish_match(m)
    assert db.close_tournament(t) is None                    # no hay jugador campeón
    t_row = db.get_tournament(t)
    assert t_row["champion_team_id"] == azules and t_row["champion_team_id"] != rojos
    assert db.player_stats(d)["tournaments_won"] == 1        # los del equipo campeón lo cuentan
    assert db.player_stats(a)["tournaments_won"] == 0


def test_migracion_agrega_columna_champion_team(tmp_path):
    import sqlite3
    path = tmp_path / "viejo.db"
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE players(id INTEGER PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL,"
        " face_consent INTEGER NOT NULL DEFAULT 0);"
        "CREATE TABLE tournaments(id INTEGER PRIMARY KEY, name TEXT NOT NULL, sport TEXT NOT NULL,"
        " owner_id INTEGER NOT NULL, rank_by TEXT NOT NULL, created_at REAL NOT NULL, closed_at REAL,"
        " champion_id INTEGER);")
    con.close()
    s = Store(path)
    cols = {r["name"] for r in s._q("PRAGMA table_info(tournaments)")}
    assert "champion_team_id" in cols
    s.close()
