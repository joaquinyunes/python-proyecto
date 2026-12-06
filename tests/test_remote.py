import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import pytest

from sportcam.remote import WebReporter
from sportcam.session import MatchSession
from sportcam.store import Store


class FakeTransport:
    """Responde como la web: POST -> 201 con id, DELETE -> 204."""
    def __init__(self, fail_first: int = 0, post_status: int = 201):
        self.calls, self.fail_first, self.post_status, self._n = [], fail_first, post_status, 0

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, json.loads(body) if body else None))
        if self.fail_first > 0:
            self.fail_first -= 1
            raise urllib.error.URLError("sin red")
        if method == "POST":
            if self.post_status != 201:
                return self.post_status, {"error": "No existe un partido con ese código"}
            self._n += 1
            return 201, {"id": f"web{self._n}", "player": "Ana"}
        return 204, None


def reporter(transport, **kw):
    return WebReporter("https://club.test/", "bqr-vcy", "clave", transport=transport, **kw)


def test_manda_la_jugada_con_clave_codigo_y_video():
    t = FakeTransport()
    r = reporter(t, clips_base_url="https://cdn.test/clips")
    assert r.report(1, "gol", "A", 10, "partido_1/evento 1_gol.mp4").result() == "web1"
    r.close()
    method, url, headers, body = t.calls[0]
    assert method == "POST" and url == "https://club.test/api/partidos/BQRVCY/eventos"
    assert headers["x-camera-key"] == "clave"
    assert body == {"type": "GOL", "side": "A", "dorsal": 10,
                    "clipUrl": "https://cdn.test/clips/partido_1/evento%201_gol.mp4"}
    assert not r.errors


def test_deshacer_anula_en_la_web_con_el_id_que_devolvio():
    t = FakeTransport()
    r = reporter(t)
    r.report(7, "atajada", "B", 1)
    assert r.undo(7).result() is True
    assert r.undo(7) is None            # ya no está: no se manda dos veces
    r.close()
    assert [c[0] for c in t.calls] == ["POST", "DELETE"]
    assert t.calls[1][1] == "https://club.test/api/partidos/BQRVCY/eventos/web1"


def test_lo_que_la_web_no_lleva_no_se_manda():
    t = FakeTransport()
    r = reporter(t)
    assert r.report(1, "triple", "A", 23) is None          # básquet
    assert r.report(2, "gol", "A", None) is None           # sin dorsal
    r.close()
    assert t.calls == [] and len(r.errors) == 1 and "dorsal" in r.errors[0]


def test_reintenta_una_vez_y_si_la_web_rechaza_queda_el_aviso():
    t = FakeTransport(fail_first=1)
    r = reporter(t)
    assert r.report(1, "gol", "A", 10).result() == "web1"
    assert len(t.calls) == 2 and not r.errors

    t2 = FakeTransport(fail_first=5)
    r2 = reporter(t2)
    assert r2.report(1, "gol", "A", 10).result() is None
    assert "no se pudo mandar" in r2.errors[0]
    assert r2.undo(1).result() is True      # nunca llegó: no hay nada que anular
    assert [c[0] for c in t2.calls] == ["POST", "POST"]

    t3 = FakeTransport(post_status=404)
    r3 = reporter(t3)
    assert r3.report(1, "gol", "A", 10).result() is None
    assert "No existe un partido" in r3.errors[0]
    for x in (r, r2, r3):
        x.close()


def test_sin_clave_no_arranca():
    with pytest.raises(ValueError):
        WebReporter("https://club.test", "ABC234", "")


def test_contra_un_servidor_http_de_verdad():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _reply(self, status, payload=None):
            raw = json.dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            received.append(("POST", self.path, self.headers["x-camera-key"], body))
            if self.headers["x-camera-key"] != "secreta":
                return self._reply(401, {"error": "No autorizado"})
            self._reply(201, {"id": "abc", "player": "Ana"})

        def do_DELETE(self):
            received.append(("DELETE", self.path, self.headers["x-camera-key"], None))
            self._reply(204)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        r = WebReporter(base, "ABC234", "secreta", timeout=3)
        assert r.report(1, "gol", "A", 10).result() == "abc"
        assert r.undo(1).result() is True
        r.close()
        assert received[0][:2] == ("POST", "/api/partidos/ABC234/eventos")
        assert received[1][:2] == ("DELETE", "/api/partidos/ABC234/eventos/abc")

        bad = WebReporter(base, "ABC234", "otra", timeout=3)
        assert bad.report(1, "gol", "A", 10).result() is None
        bad.close()
        assert "No autorizado" in bad.errors[0]
    finally:
        server.shutdown()


class RecordingReporter:
    def __init__(self):
        self.reported, self.undone, self.closed = [], [], False

    def report(self, event_id, key, side, dorsal, clip=None):
        self.reported.append((event_id, key, side, dorsal, clip))

    def undo(self, event_id):
        self.undone.append(event_id)

    def close(self, wait=True):
        self.closed = True


class NoHands:
    def read(self, frame, t):
        return []


def test_la_sesion_reporta_cada_jugada_y_lo_que_se_deshace():
    db = Store(":memory:")
    ana, beto = db.add_player("Ana"), db.add_player("Beto")
    m = db.create_match("futbol")
    db.add_match_player(m, ana, "A", dorsal=10)
    db.add_match_player(m, beto, "B", dorsal=7)
    rep = RecordingReporter()
    s = MatchSession(db, m, hands=NoHands(), reporter=rep)
    s.process(np.zeros((90, 160, 3), np.uint8), t=0.0)

    gol = s.record_manual("gol", dorsal=10)
    s.record_manual("atajada", dorsal=7)
    assert rep.reported == [(gol.event_id, "gol", "A", 10, None),
                            (gol.event_id + 1, "atajada", "B", 7, None)]
    s.undo_last()
    assert rep.undone == [gol.event_id + 1]
    s.close()
    assert rep.closed
    db.close()


def test_el_replay_por_defecto_guarda_5_minutos():
    from sportcam.replay import ReplayBuffer
    rb = ReplayBuffer()
    assert rb.seconds == 300
    rb.close()
    db = Store(":memory:")
    m = db.create_match("futbol")
    assert MatchSession(db, m, hands=NoHands()).clip_seconds == 300
    db.close()
