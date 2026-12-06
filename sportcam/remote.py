"""Manda las jugadas de la cámara a la web del club (SportCenter Pro).

En la web cada partido tiene una planilla con un código (ej. "BQRVCY") y los jugadores se
suman con su equipo (A/B) y su número de camiseta. La cámara manda cada jugada así:

    POST {web}/api/partidos/{codigo}/eventos
    x-camera-key: {clave}
    {"type": "GOL", "side": "A", "dorsal": 10, "clipUrl": "https://.../gol.mp4"}

y la web se la suma al jugador que tiene ese dorsal en ese equipo, como estadística
verificada. Si en la cancha se hace el gesto de deshacer, se anula también en la web.

Los envíos van en un hilo aparte y en orden: si la red falla, la cámara sigue andando y el
error queda en `errors`. La web solo lleva fútbol (gol, asistencia, atajada); lo demás no se
manda.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable
from urllib.parse import quote

log = logging.getLogger(__name__)

# clave del evento en sportcam -> tipo en la web
WEB_EVENT = {"gol": "GOL", "asistencia": "ASISTENCIA", "atajada": "ATAJADA"}

# (método, url, headers, body o None) -> (status, json de respuesta o None)
Transport = Callable[[str, str, dict, bytes | None], tuple[int, dict | None]]


def _urllib_transport(timeout: float) -> Transport:
    def send(method: str, url: str, headers: dict, body: bytes | None):
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:      # 4xx/5xx: se devuelve el cuerpo para el aviso
            raw = e.read()
            try:
                return e.code, (json.loads(raw) if raw else None)
            except ValueError:
                return e.code, None
    return send


class WebReporter:
    """Reporta jugadas de UN partido a la web. `game_code` es el código de la planilla web.

    `clips_base_url` (opcional) es la dirección https donde quedan publicados los clips
    (ej. un bucket sincronizado con la carpeta de clips): el video de cada gol se manda como
    `clips_base_url + ruta del clip`.
    """

    def __init__(self, base_url: str, game_code: str, camera_key: str, *,
                 clips_base_url: str | None = None, timeout: float = 5.0, retries: int = 1,
                 transport: Transport | None = None):
        if not camera_key:
            raise ValueError("falta la clave de la cámara (CAMERA_API_KEY de la web)")
        self.base_url = base_url.rstrip("/")
        self.game_code = game_code.strip().upper().replace("-", "").replace(" ", "")
        self.camera_key = camera_key
        self.clips_base_url = clips_base_url.rstrip("/") + "/" if clips_base_url else None
        self.retries = retries
        self._send = transport or _urllib_transport(timeout)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sportcam-web")
        self._remote: dict[int, Future] = {}     # id local del evento -> Future con el id en la web
        self.errors: list[str] = []

    # ------------------------------------------------------------------ API
    def report(self, local_event_id: int, event_key: str, side: str, dorsal: int | None,
               clip_path: str | None = None) -> Future | None:
        """Encola el envío de una jugada. Devuelve el Future con el id en la web (o None si
        esa jugada no se manda)."""
        kind = WEB_EVENT.get(event_key)
        if kind is None:
            return None
        if dorsal is None:
            self._fail(f"evento {local_event_id}: el jugador no tiene dorsal, no se manda a la web")
            return None
        body = {"type": kind, "side": side, "dorsal": int(dorsal)}
        if clip_path and self.clips_base_url:
            body["clipUrl"] = self.clips_base_url + quote(clip_path.replace("\\", "/"))
        future = self._pool.submit(self._post_event, local_event_id, body)
        self._remote[local_event_id] = future
        return future

    def undo(self, local_event_id: int) -> Future | None:
        """Anula en la web una jugada que se deshizo en la cancha."""
        sent = self._remote.pop(local_event_id, None)
        if sent is None:
            return None
        # El pool tiene un solo hilo: este pedido corre después del envío original.
        return self._pool.submit(self._delete_event, local_event_id, sent)

    def close(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait)

    # ------------------------------------------------------------- internos
    def _headers(self) -> dict:
        return {"content-type": "application/json", "x-camera-key": self.camera_key}

    def _url(self, *parts: str) -> str:
        return "/".join([self.base_url, "api/partidos", quote(self.game_code), "eventos",
                         *map(quote, parts)])

    def _fail(self, msg: str) -> None:
        self.errors.append(msg)
        log.error(msg)

    def _call(self, method: str, url: str, body: bytes | None):
        for attempt in range(self.retries + 1):
            try:
                return self._send(method, url, self._headers(), body)
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                if attempt == self.retries:
                    raise
                log.warning("web sin respuesta (%s), reintentando", e)
                time.sleep(0.5 * (attempt + 1))
        raise AssertionError("inalcanzable")

    def _post_event(self, local_event_id: int, body: dict) -> str | None:
        try:
            status, data = self._call("POST", self._url(), json.dumps(body).encode())
        except Exception as e:      # noqa: BLE001 - la red no debe tumbar la cámara
            self._fail(f"evento {local_event_id}: no se pudo mandar a la web ({e})")
            return None
        if status != 201 or not data or "id" not in data:
            error = (data or {}).get("error", f"HTTP {status}")
            self._fail(f"evento {local_event_id}: la web lo rechazó ({error})")
            return None
        return data["id"]

    def _delete_event(self, local_event_id: int, sent: Future) -> bool:
        remote_id = sent.result()
        if remote_id is None:       # nunca llegó a la web: no hay nada que anular
            return True
        try:
            status, data = self._call("DELETE", self._url(remote_id), None)
        except Exception as e:      # noqa: BLE001
            self._fail(f"evento {local_event_id}: no se pudo anular en la web ({e})")
            return False
        if status != 204:
            error = (data or {}).get("error", f"HTTP {status}")
            self._fail(f"evento {local_event_id}: la web no lo anuló ({error})")
            return False
        return True
