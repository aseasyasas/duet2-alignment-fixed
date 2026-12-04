"""Глобальное состояние клиента и логика безопасных последовательностей движения."""
from __future__ import annotations

import math
import threading
from typing import Any, Dict, Iterable, List, Optional, Set

from config_store import (
    BOARD_ID_RE, ValidationError, get_axis_map, load_config, normalize_axis,
    _ensure_number, _validate_feedrate, _validate_position_limits,
)
from duet_client import DuetClient, DuetError, MockDuetClient

# Одна глобальная блокировка сериализует ВСЕ операции с основной платой и реестром сессий.
_op_lock = threading.RLock()
_client = None
_position_cache: Dict[str, float] = {}
_position_cache_valid: bool = False
# Оси без концевика, для которых оператор вручную установил опору (G92).
_manual_reference: Set[str] = set()
# Флаг сохраняет требование явного восстановления после сбоя, даже если клиент
# был переподключён. Снимается только после успешного POST /api/recover.
_unresolved_motion_required: bool = False
_unresolved_board = None


class BoardSession:
    """Изолированное состояние подключения и безопасности для отдельной вкладки платы."""

    def __init__(self, board_id: str):
        self.board_id = board_id
        self.lock = threading.RLock()
        self.client: Any = None
        self.position_cache: Dict[str, float] = {}
        self.position_cache_valid: bool = False
        self.manual_reference: Set[str] = set()
        self.unresolved_motion_required: bool = False
        self.unresolved_board: Any = None


class _DefaultSessionProxy:
    """Проксирует сессию 'default' к модульным переменным обратной совместимости."""

    board_id = "default"

    @property
    def lock(self) -> threading.RLock:
        return _op_lock

    @property
    def client(self) -> Any:
        return _client

    @client.setter
    def client(self, value: Any) -> None:
        global _client
        _client = value

    @property
    def position_cache(self) -> Dict[str, float]:
        return _position_cache

    @property
    def position_cache_valid(self) -> bool:
        return _position_cache_valid

    @position_cache_valid.setter
    def position_cache_valid(self, value: bool) -> None:
        global _position_cache_valid
        _position_cache_valid = bool(value)

    @property
    def manual_reference(self) -> Set[str]:
        return _manual_reference

    @property
    def unresolved_motion_required(self) -> bool:
        return _unresolved_motion_required

    @unresolved_motion_required.setter
    def unresolved_motion_required(self, value: bool) -> None:
        global _unresolved_motion_required
        _unresolved_motion_required = bool(value)

    @property
    def unresolved_board(self) -> Any:
        return _unresolved_board

    @unresolved_board.setter
    def unresolved_board(self, value: Any) -> None:
        global _unresolved_board
        _unresolved_board = value


_default_session = _DefaultSessionProxy()
_sessions: Dict[str, BoardSession] = {}


def get_session(board_id: str = "default") -> Any:
    if board_id == "default":
        return _default_session
    if not BOARD_ID_RE.fullmatch(board_id):
        raise ValidationError("Некорректный идентификатор вкладки платы")
    with _op_lock:
        session = _sessions.get(board_id)
        if session is None:
            session = BoardSession(board_id)
            _sessions[board_id] = session
        return session


def drop_session(board_id: str) -> None:
    if board_id == "default":
        raise ValidationError("Нельзя закрыть сессию основной платы")
    if not BOARD_ID_RE.fullmatch(board_id):
        raise ValidationError("Некорректный идентификатор вкладки платы")
    with _op_lock:
        _sessions.pop(board_id, None)


def _board_identity(client):
    return client.base if isinstance(client, DuetClient) else "mock"


def ensure_recovery_target(client, board_id: str = "default"):
    session = get_session(board_id)
    if session.unresolved_motion_required and _board_identity(client) != session.unresolved_board:
        raise DuetError("Для восстановления подключитесь к той плате, на которой прервалась команда")


def get_client(board_id: str = "default") -> Any:
    session = get_session(board_id)
    with session.lock:
        if session.client is None:
            if board_id != "default":
                raise DuetError("Вкладка платы не подключена — нажмите «Подключиться» для этой вкладки")
            board = load_config().get("board", {})
            if board.get("mock", False):
                session.client = MockDuetClient()
            else:
                session.client = DuetClient(board.get("ip", ""), board.get("password", ""))
        return session.client


def reset_client(board_id: str = "default") -> None:
    session = get_session(board_id)
    with session.lock:
        old_client = session.client
        if old_client is not None and (
            getattr(old_client, "motion_unconfirmed", False)
            or getattr(old_client, "inconsistent", False)
        ):
            if not session.unresolved_motion_required:
                session.unresolved_board = _board_identity(old_client)
            session.unresolved_motion_required = True
        session.client = None
        session.position_cache.clear()
        session.position_cache_valid = False
        session.manual_reference.clear()


def clear_unresolved_motion_state(board_id: str = "default") -> None:
    """Очищает требование явного восстановления после успешного recover."""
    session = get_session(board_id)
    with session.lock:
        session.unresolved_motion_required = False


def _ensure_motion_confirmed(client: Any, board_id: str = "default") -> None:
    """Блокирует движение, если состояние не подтверждено (BLOCKER-2).

    Неподтверждённое движение не «прощается» автоматически: до явного
    восстановления (POST /api/recover) state-changing операции отклоняются.
    """
    session = get_session(board_id)
    if (
        session.unresolved_motion_required
        or getattr(client, "motion_unconfirmed", False)
        or getattr(client, "inconsistent", False)
    ):
        raise DuetError("Состояние движения не подтверждено — требуется явное восстановление (POST /api/recover)")


def ensure_kinematics_applied(client: Any, config: Dict[str, Any], board_id: str = "default") -> None:
    """Гарантирует передачу геометрии винта и параметров ШД (G21, M350, M92, M906, M203, M201, M566) на плату."""
    session = get_session(board_id)
    if not getattr(client, "kinematics_applied", False):
        axes = config.get("axes", [])
        client.apply_axis_config(axes)
        for axis_cfg in axes:
            if int(axis_cfg.get("current_mA", 0)) == 0:
                session.manual_reference.discard(axis_cfg["letter"])


def _run_motion_sequence(client: Any, commands: List[str]) -> None:
    """Отправляет последовательность команд; при сбое пытается восстановить G90."""
    try:
        client.send_gcodes(commands)
    except DuetError as exc:
        recovered = False
        try:
            client.send_gcode("G90")
            recovered = True
        except DuetError:
            pass
        if not recovered:
            client.inconsistent = True
            raise DuetError(f"{exc}; также не удалось восстановить абсолютный режим (G90) — переподключитесь") from exc
        raise DuetError(f"{exc}; абсолютный режим (G90) восстановлен") from exc


def _build_absolute_move(position: Dict[str, float], config: Dict[str, Any],
                         check_limits: bool = True, feedrate: Optional[float] = None) -> List[str]:
    """Собирает G-команды абсолютного перемещения (G90 + G1) в заданную позицию."""
    axis_map = get_axis_map(config)
    parts = []
    for raw_axis, value in position.items():
        axis = normalize_axis(raw_axis, config)
        if not axis_map[axis].get("allow_absolute", True):
            raise ValidationError(f"Ось '{axis}' запрещена для абсолютных перемещений")
        value = _ensure_number(value, f"position.{axis}")
        # Проверяем именно то значение, которое будет отправлено в G1.
        rounded_value = round(value, 4)
        if check_limits:
            _validate_position_limits(axis_map[axis], rounded_value)
        parts.append(f"{axis}{rounded_value:.4f}")
    if not parts:
        raise ValidationError("Нет осей для перемещения")
    rate = feedrate if feedrate is not None else config["defaults"]["macro_feedrate_mm_min"]
    rate = round(rate)
    return ["G90", f"G1 {' '.join(parts)} F{rate:.0f}"]


def _home_commands(config: Dict[str, Any], requested_axes: List[str], client: Any = None, board_id: str = "default") -> tuple:
    """Собирает команды хоуминга.

    - оси с концевиком: G28 — физическое установление опоры;
    - оси без концевика: goto сохранённой позиции (НЕ установление опоры,
      требует уже установленной ручной опоры и достоверной позиции).
    """
    axis_map = get_axis_map(config)
    requested_axes = [normalize_axis(a, config) for a in requested_axes]
    endstop_axes = [a for a in requested_axes if axis_map[a].get("has_endstop", False)]
    goto_axes = [a for a in requested_axes if not axis_map[a].get("has_endstop", False)]
    commands: List[str] = []
    if endstop_axes:
        rate = config["defaults"].get("homing_feedrate_mm_min", 300)
        commands.append(f"G28 {' '.join(endstop_axes)} F{rate:.0f}")
    if goto_axes:
        # goto — абсолютное перемещение: опора и позиция должны быть известны.
        if client is not None:
            ensure_homing_allowed(client, config, goto_axes, board_id=board_id)
            client.get_position()  # подтвердить достоверность позиции
        home = config["defaults"].get("home_position", {})
        goto_target: Dict[str, float] = {}
        for a in goto_axes:
            target = float(home.get(a, 0.0))
            _validate_position_limits(axis_map[a], target)
            goto_target[a] = target
        rate = config["defaults"].get("homing_feedrate_mm_min", 300)
        _validate_feedrate(axis_map, goto_axes, rate, "перехода")
        commands += _build_absolute_move(goto_target, config, check_limits=True, feedrate=rate)
    return commands, endstop_axes, goto_axes


def ensure_homing_allowed(client: Any, config: Dict[str, Any], axes: Iterable[str], board_id: str = "default") -> None:
    session = get_session(board_id)
    checked_axes = list(axes)
    axis_map = get_axis_map(config)
    required_axes = [axis for axis in checked_axes if axis_map[axis].get("require_homed", True)]
    if not required_axes or not config["defaults"].get("require_homed_before_motion", True):
        return
    endstop_required = [axis for axis in required_axes if axis_map[axis].get("has_endstop", False)]
    manual_required = [axis for axis in required_axes if not axis_map[axis].get("has_endstop", False)]
    if endstop_required:
        homed = client.get_homed_axes()
        if homed is None:
            # Неизвестно — разрешаем только при явном allow_unverified_homing.
            if config["defaults"].get("allow_unverified_homing", False):
                pass
            else:
                raise ValidationError("Не удалось проверить выполнение команды Home для осей. Либо выполните команду Home, либо явно разрешите движение без проверки (allow_unverified_homing)")
        else:
            missing = [axis for axis in endstop_required if axis not in homed]
            if missing:
                raise ValidationError(f"Оси {', '.join(missing)} не прошли поиск начальной точки (команда Home)")
    if manual_required:
        missing = [axis for axis in manual_required if axis not in session.manual_reference]
        if missing:
            raise ValidationError(
                f"Оси {', '.join(missing)} не имеют заданной нулевой точки — "
                "задайте её вручную (кнопка «Задать нулевую точку»)"
            )


def _validate_relative_target(axis_cfg: Dict[str, Any], pos: Dict[str, float], axis: str, delta: float) -> None:
    if "min_position" not in axis_cfg and "max_position" not in axis_cfg:
        return
    if axis not in pos:
        raise DuetError(f"Текущая позиция оси '{axis}' неизвестна — невозможно проверить пределы")
    current = pos[axis]
    if not isinstance(current, (int, float)) or isinstance(current, bool) or not math.isfinite(float(current)):
        raise DuetError(f"Текущая позиция оси '{axis}' некорректна")
    target = float(current) + delta
    if "min_position" in axis_cfg and target < axis_cfg["min_position"] - 1e-9:
        raise ValidationError(f"Целевая координата {target:.4f} для оси '{axis}' меньше min_position={axis_cfg['min_position']}")
    if "max_position" in axis_cfg and target > axis_cfg["max_position"] + 1e-9:
        raise ValidationError(f"Целевая координата {target:.4f} для оси '{axis}' больше max_position={axis_cfg['max_position']}")
