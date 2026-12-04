"""Клиент для управления платой Duet (RepRapFirmware) по HTTP.

Поддерживаются два независимых транспорта:

- standalone RRF 2.x/3.x — основной путь: rr_connect, rr_gcode, rr_reply,
  rr_status, rr_model. Версия прошивки читается из данных платы (rr_model).
- DuetSoftwareFramework (внешний SBC) — опционально: /machine/connect,
  /machine/code (text/plain + X-Session-Key), /machine/status, /machine/model.

Команды, меняющие состояние платы, отправляются ровно один раз; при потере
ответа результат помечается как неподтверждённый.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Set

import requests

from duet_errors import DuetAuthError, DuetBusyError, DuetError
from duet_mock import MockDuetClient  # re-export для обратной совместимости

PROTOCOL_RRF = "rrf"
PROTOCOL_SBC = "sbc"

# Команды, меняющие состояние платы: их нельзя автоматически повторять.
_MUTATING_PREFIXES = (
    "G1", "G20", "G21", "G28", "G90", "G91", "G92",
    "M17", "M18", "M92", "M201", "M203", "M350", "M566", "M906",
)


def _fmt_gcode_num(value: float) -> str:
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text if text and text != "-0" else "0"


def _is_mutating_gcode(code: str) -> bool:
    head = code.strip().upper()
    return any(head.startswith(p) for p in _MUTATING_PREFIXES)


class DuetClient:
    """Обёртка над HTTP API платы Duet."""

    def __init__(self, ip: str, password: str = "", port: int = 80, timeout: float = 5.0, session=None):
        self.ip = ip
        self.password = password
        self.port = port
        self.timeout = timeout
        self.idle_timeout = max(timeout, 60.0)
        self.base = f"http://{ip}:{port}"
        self.protocol: Optional[str] = None
        self.major: Optional[int] = None
        self.firmware_name: Optional[str] = None
        self.firmware_version: Optional[str] = None
        self.session_key: Optional[str] = None
        self.motion_unconfirmed: bool = False
        self.inconsistent: bool = False
        self.kinematics_applied: bool = False
        self.session = session if session is not None else requests.Session()
        if session is None:
            self.session.trust_env = False

    def _request(self, method: str, path: str, *, params: Optional[dict] = None,
                 headers: Optional[dict] = None, data: Any = None,
                 mutating: bool = False) -> str:
        """HTTP-запрос. Чтения повторяются ограниченно; мутации — ровно один раз."""
        if self.session_key and path.startswith("/machine/"):
            headers = dict(headers or {}, **{"X-Session-Key": self.session_key})
        retries = 1 if mutating else 3
        last_error: Optional[Exception] = None
        for attempt in range(retries):
            try:
                response = self.session.request(
                    method,
                    self.base + path,
                    params=params,
                    headers=headers,
                    data=data,
                    timeout=self.timeout,
                    allow_redirects=False,
                )
                if response.status_code in (401, 403):
                    raise DuetAuthError(f"Не авторизован (HTTP {response.status_code}) при {method} {path} на {self.base}")
                if response.status_code == 503:
                    raise DuetBusyError(f"Плата занята (HTTP 503) при {method} {path} на {self.base}")
                if 300 <= response.status_code < 400:
                    raise DuetError(f"Неожиданное перенаправление при {method} {path}")
                if response.status_code == 404:
                    raise DuetError(f"HTTP 404 при {method} {path}")
                response.raise_for_status()
                return response.text
            except (DuetAuthError, DuetBusyError):
                raise
            except requests.RequestException as exc:
                last_error = exc
                if mutating:
                    # Потеря ответа на изменяющую команду не означает отказ платы;
                    # повторять команду нельзя.
                    break
                if attempt < retries - 1:
                    time.sleep(0.2 * (attempt + 1))
        if params and "password" in params:
            raise DuetError(f"Ошибка связи при {method} {path} на {self.base}") from None
        if mutating and isinstance(last_error, requests.RequestException):
            raise DuetError(
                f"Результат команды не подтверждён (соединение потеряно до ответа на {method} {path}): {last_error}"
            )
        raise DuetError(f"HTTP {method} {path} для {self.base} не удался: {last_error}")

    def _get(self, path: str, params: Optional[dict] = None, mutating: bool = False) -> str:
        return self._request("GET", path, params=params, mutating=mutating)

    def connect(self) -> int:
        """Подключается и возвращает мажорную версию прошивки (2/3) или 0, если неизвестна."""
        self.protocol = None
        self.session_key = None
        self.major = None
        try:
            if self.password:
                self._login_rr()
            try:
                status = self._rr_status_json()
            except DuetAuthError:
                if self.password:
                    raise
                self._login_rr()
                status = self._rr_status_json()
            if not isinstance(status.get("status"), str) or not status["status"]:
                raise DuetError("Некорректный ответ /rr_status")
            self.protocol = PROTOCOL_RRF
            self._detect_firmware_rr()
            return self.major or 0
        except (DuetAuthError, DuetBusyError):
            raise
        except DuetError as exc:
            standalone_error = str(exc)

        try:
            self._connect_sbc()
            self.protocol = PROTOCOL_SBC
            self._detect_firmware_sbc()
            return self.major or 0
        except DuetError as exc:
            self.protocol = None
            raise DuetError(f"Не удалось подключиться к {self.ip}. Duet: {standalone_error}. SBC: {exc}") from exc

    def _login_rr(self) -> None:
        raw = self._get("/rr_connect", params={"password": self.password} if self.password else None)
        try:
            reply = json.loads(raw)
        except ValueError:
            reply = None
        if not isinstance(reply, dict) or type(reply.get("err")) is not int:
            raise DuetError("Некорректный ответ /rr_connect")
        if reply["err"] == 1:
            raise DuetAuthError("Плата отклонила пароль доступа Duet")
        if reply["err"] == 2:
            raise DuetBusyError("На плате нет свободных сеансов подключения")
        if reply["err"]:
            raise DuetError(f"Ошибка подключения Duet: {reply['err']}")

    def _detect_firmware_rr(self) -> None:
        try:
            self._apply_firmware_info(self._rr_model())
        except DuetError:
            self.major = None
            self.firmware_name = None
            self.firmware_version = None

    def _detect_firmware_sbc(self) -> None:
        try:
            self._apply_firmware_info(self._machine_model())
        except DuetError:
            self.major = None

    def _apply_firmware_info(self, data: Dict[str, Any]) -> None:
        if not isinstance(data, dict):
            return
        boards = data.get("boards")
        if isinstance(boards, list) and boards and isinstance(boards[0], dict):
            data = {**data, **boards[0]}
        name = data.get("firmwareName") or data.get("firmware")
        version = data.get("firmwareVersion")
        self.firmware_name = str(name) if name else None
        self.firmware_version = str(version) if version else None
        text = " ".join(x for x in (self.firmware_name, self.firmware_version) if x)
        match = re.search(r"\b([23])\.\d", text)
        if match:
            self.major = int(match.group(1))
            return
        match = re.search(r"\b([23])(?:\D|$)", text)
        if match:
            self.major = int(match.group(1))
            return
        self.major = None

    def _connect_sbc(self) -> None:
        params = {"password": self.password} if self.password else None
        raw = self._get("/machine/connect", params=params)
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if not isinstance(data, dict) or not data.get("sessionKey"):
            raise DuetError("Ответ /machine/connect не содержит ключа сеанса")
        self.session_key = str(data["sessionKey"])

    def _rr_model(self) -> Dict[str, Any]:
        raw = self._get("/rr_model", params={"flags": "d4v"})
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        if isinstance(data, dict):
            data = data.get("result", data)
        return data if isinstance(data, dict) else {}

    def _machine_model(self) -> Dict[str, Any]:
        raw = self._get("/machine/model")
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _rr_status_json(self) -> Dict[str, Any]:
        raw = self._get("/rr_status")
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _rr_reply_text(self) -> str:
        raw = self._get("/rr_reply")
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and "reply" in data:
                return str(data["reply"])
        except ValueError:
            pass
        return raw

    def _send_rr_gcode_once(self, code: str) -> None:
        """Отправляет G-код через /rr_gcode ровно один раз (без повторов)."""
        self._get("/rr_gcode", params={"gcode": code}, mutating=True)

    def _sbc_send_code(self, code: str) -> None:
        headers = {"Content-Type": "text/plain"}
        raw = self._request("POST", "/machine/code", headers=headers, data=code, mutating=True)
        self._check_reply_errors(code, raw)

    def _wait_idle(self, timeout: Optional[float] = None) -> None:
        deadline = time.time() + (timeout if timeout is not None else self.idle_timeout)
        while time.time() < deadline:
            status = self._rr_status_json().get("status")
            if status in ("I", "idle"):
                return
            time.sleep(0.05)
        raise DuetError("Таймаут ожидания завершения операции на плате")

    def _check_reply_errors(self, code: str, reply: str) -> None:
        for line in reply.splitlines():
            stripped = line.strip()
            if "Error:" in stripped or stripped.startswith("Error"):
                raise DuetError(f"Плата вернула ошибку на '{code}': {stripped}")

    def _drain_reply(self) -> None:
        """Сбрасывает накопленные старые reply, чтобы не перепутать их с ответом новой команды."""
        self._rr_reply_text()

    def _rr_send(self, code: str, require_reply: bool = False) -> str:
        """Отправляет G-код по rr_* и возвращает ответ, привязанный именно к этой команде.

        Перед отправкой буфер rr_reply осушается, поэтому прочитанный после
        завершения reply гарантированно относится к нашей команде (или пуст,
        если команда не порождает вывода).
        """
        self._drain_reply()
        self._send_rr_gcode_once(code)
        self._wait_idle()
        reply = self._rr_reply_text()
        self._check_reply_errors(code, reply)
        if require_reply and not reply.strip():
            raise DuetError(f"Ответ на команду '{code}' не получен")
        return reply

    def send_gcode(self, code: str) -> None:
        code = code.strip()
        if not code:
            return
        if self.protocol is None:
            self.connect()
        if self.protocol == PROTOCOL_SBC:
            try:
                self._sbc_send_code(code)
            except DuetError as exc:
                if _is_mutating_gcode(code):
                    self.motion_unconfirmed = True
                raise
            return
        try:
            self._rr_send(code)
        except DuetAuthError:
            # Команда могла быть отправлена до 401; с этого момента результат
            # должен считаться неподтверждённым.
            if _is_mutating_gcode(code):
                self.motion_unconfirmed = True
            self.major = None
            try:
                self.connect()
                self._get("/rr_status")
            except DuetError:
                pass
            raise DuetError("Команда не подтверждена: получен HTTP 401 после отправки; команда не повторена")
        except DuetError as exc:
            if _is_mutating_gcode(code):
                self.motion_unconfirmed = True
            raise

    def send_gcodes(self, codes: Iterable[str]) -> None:
        for code in codes:
            self.send_gcode(code)

    @staticmethod
    def _extract_axes(data: Any) -> List[Dict[str, Any]]:
        if not isinstance(data, dict):
            return []
        move = data.get("move")
        if isinstance(move, dict):
            axes = move.get("axes")
        else:
            axes = data.get("axes")
        if isinstance(axes, list):
            return [a for a in axes if isinstance(a, dict)]
        return []

    @staticmethod
    def _position_from_model(data: Any) -> Dict[str, float]:
        pos: Dict[str, float] = {}
        for ax in DuetClient._extract_axes(data):
            letter = ax.get("letter")
            if not (isinstance(letter, str) and letter):
                continue
            value = ax.get("userPosition")
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
                pos[letter] = float(value)
        return pos

    def get_position(self) -> Dict[str, float]:
        """Возвращает текущие координаты осей; пустой/неполный ответ — ошибка."""
        if self.protocol is None:
            self.connect()
        if self.protocol == PROTOCOL_SBC:
            pos = self._position_from_model(self._machine_model())
            if pos:
                return pos
            raise DuetError("Позиция неизвестна: /machine/model не содержит координат осей")
        try:
            pos = self._position_from_model(self._rr_model())
        except DuetError:
            pos = {}
        if pos:
            return pos
        reply = self._rr_send("M114", require_reply=True)
        pos = self._parse_m114(reply)
        if not pos:
            raise DuetError("Позиция неизвестна: ответ M114 пуст или некорректен")
        return pos

    def get_homed_axes(self) -> Optional[Set[str]]:
        """Множество homed-осей; None — данные недоступны (неизвестно).

        Пустое множество означает достоверно «ни одна ось не homed».
        """
        if self.protocol is None:
            self.connect()
        try:
            model = self._machine_model() if self.protocol == PROTOCOL_SBC else self._rr_model()
        except DuetError:
            return None
        axes = self._extract_axes(model)
        if not axes:
            return None
        homed: Set[str] = set()
        for ax in axes:
            letter = ax.get("letter")
            if isinstance(letter, str) and letter and ax.get("homed"):
                homed.add(letter)
        return homed

    def resync(self) -> None:
        """Читает текущее состояние платы (НЕ снимает флаги неподтверждённости)."""
        if self.protocol == PROTOCOL_SBC:
            self._machine_model()
        else:
            self._get("/rr_status")
            self._rr_model()

    def recover(self) -> None:
        """Явная процедура восстановления после неподтверждённого движения/сбоя.

        Принудительно возвращает абсолютный режим (G90) и проверяет, что позиция
        читается. Флаги снимаются ТОЛЬКО при полном успехе.
        """
        self.send_gcode("G90")
        self.get_position()
        self.motion_unconfirmed = False
        self.inconsistent = False

    @staticmethod
    def _parse_m114(text: str) -> Dict[str, float]:
        pos: Dict[str, float] = {}
        for token in text.replace(",", " ").split():
            if token.lower().startswith("count"):
                # После слова Count начинаются счётчики шагов; больше координат нет.
                break
            if len(token) >= 2 and ":" in token and token[0] in "XYZUVWABC":
                try:
                    value = float(token.split(":", 1)[1])
                    if math.isfinite(value):
                        pos[token[0]] = value
                except ValueError:
                    pass
        return pos

    def set_units_mm(self) -> None:
        self.send_gcode("G21")

    def set_microstepping(self, microsteps: Dict[str, int]) -> None:
        """Устанавливает микрошаг (M350). На Duet 2 WiFi (TMC2660) интерполяция I1 поддерживается только для 16x."""
        interp_parts = [f"{k}{int(v)}" for k, v in microsteps.items() if int(v) == 16]
        raw_parts = [f"{k}{int(v)}" for k, v in microsteps.items() if int(v) != 16]
        if interp_parts:
            self.send_gcode(f"M350 {' '.join(interp_parts)} I1")
        if raw_parts:
            self.send_gcode(f"M350 {' '.join(raw_parts)} I0")

    def set_steps_per_mm(self, steps_per_mm: Dict[str, float]) -> None:
        parts = " ".join(f"{k}{_fmt_gcode_num(v)}" for k, v in steps_per_mm.items())
        if parts:
            self.send_gcode(f"M92 {parts}")

    def set_currents(self, currents: Dict[str, float]) -> None:
        parts = " ".join(f"{k}{int(v)}" for k, v in currents.items())
        if parts:
            self.send_gcode(f"M906 {parts}")

    def set_speeds(self, speeds: Dict[str, float]) -> None:
        parts = " ".join(f"{k}{int(v)}" for k, v in speeds.items())
        if parts:
            self.send_gcode(f"M203 {parts}")

    def set_accelerations(self, accelerations: Dict[str, float]) -> None:
        parts = " ".join(f"{k}{_fmt_gcode_num(v)}" for k, v in accelerations.items())
        if parts:
            self.send_gcode(f"M201 {parts}")

    def set_jerks(self, jerks: Dict[str, float]) -> None:
        parts = " ".join(f"{k}{_fmt_gcode_num(v)}" for k, v in jerks.items())
        if parts:
            self.send_gcode(f"M566 {parts}")

    def apply_axis_config(self, axes: Iterable[Dict[str, Any]]) -> None:
        """Применяет геометрию винта и динамику к плате.

        Порядок критичен для RepRapFirmware: M350 обязательно ДО M92, иначе
        смена микрошага автоматически перемасштабирует шаги/мм.
        """
        axes_list = list(axes)
        self.set_units_mm()
        if axes_list:
            self.set_microstepping({a["letter"]: int(a["microstepping"]) for a in axes_list})
            self.set_steps_per_mm({a["letter"]: float(a["steps_per_mm"]) for a in axes_list})
            self.set_currents({a["letter"]: float(a["current_mA"]) for a in axes_list})
            self.set_speeds({a["letter"]: float(a["speed_mm_min"]) for a in axes_list})
            self.set_accelerations({a["letter"]: float(a["acceleration_mm_s2"]) for a in axes_list})
            self.set_jerks({a["letter"]: float(a["jerk_mm_min"]) for a in axes_list})
        self.kinematics_applied = True

    def motors_off(self) -> None:
        self.send_gcode("M18")

    def motors_on(self) -> None:
        self.send_gcode("M17")
