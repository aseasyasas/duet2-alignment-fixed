"""Загрузка, валидация и сохранение config.json / macros.json."""
from __future__ import annotations

import ipaddress
import json
import math
import os
import re
import threading
from typing import Any, Dict, Iterable, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
MACROS_PATH = os.path.join(BASE_DIR, "macros.json")

AXIS_RE = re.compile(r"^[A-Z]$")
BOARD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
VALID_MICROSTEPS = (1, 2, 4, 8, 16, 32, 64, 128, 256)

# Параметры по умолчанию рассчитаны под винтовой ШД 28H30H0604A2 (1.8°, 0.6 А):
# микрошаг 16x, ход винта 2.0 мм/об -> (360 / 1.8) * 16 / 2.0 = 1600 шагов/мм.
DEFAULT_STEP_ANGLE_DEG = 1.8
DEFAULT_MICROSTEPPING = 16
DEFAULT_SCREW_LEAD_MM = 2.0
DEFAULT_CURRENT_MA = 600.0
DEFAULT_SPEED_MM_MIN = 300.0
DEFAULT_ACCELERATION_MM_S2 = 25.0
DEFAULT_JERK_MM_MIN = 12.0

DEFAULT_CONFIG = {
    "board": {
        "ip": "192.168.1.100",
        "password": "",
        "mock": True,
        "allow_raw_gcode": False,
        "bind_host": "127.0.0.1",
        "port": 5000,
        "debug": False,
    },
    "saved_boards": [],
    "axes": [],
    "defaults": {
        "step_mm": 0.1,
        "feedrate_mm_min": 120.0,
        "macro_feedrate_mm_min": 120.0,
        "homing_feedrate_mm_min": 120.0,
        "require_homed_before_motion": True,
        "allow_unverified_homing": False,
        "confirm_macros": True,
        "home_position": {},
    },
}

DEFAULT_STEPS = [
    {"plus": 0.01, "minus": 0.01},
    {"plus": 0.05, "minus": 0.05},
    {"plus": 0.1, "minus": 0.1},
    {"plus": 0.25, "minus": 0.25},
    {"plus": 0.5, "minus": 0.5},
    {"plus": 1.0, "minus": 1.0},
]

_file_lock = threading.RLock()


class ValidationError(Exception):
    """Ошибка валидации пользовательского ввода или конфигурации."""


def load_json(path: str, default: Any) -> Any:
    with _file_lock:
        if not os.path.exists(path):
            return default
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)


def save_json(path: str, data: Any) -> None:
    """Атомарная запись JSON: временный файл + os.replace."""
    with _file_lock:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)


def _ensure_number(value: Any, name: str, *, min_value: Optional[float] = None, max_value: Optional[float] = None) -> float:
    """Строгая проверка числа: только bool/int/float, конечное значение."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"Поле '{name}' должно быть числом")
    num = float(value)
    if not math.isfinite(num):
        raise ValidationError(f"Поле '{name}' должно быть конечным числом")
    if min_value is not None and num < min_value:
        raise ValidationError(f"Поле '{name}' должно быть >= {min_value}")
    if max_value is not None and num > max_value:
        raise ValidationError(f"Поле '{name}' должно быть <= {max_value}")
    return num


def _ensure_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value in (0, 1):
        return bool(value)
    raise ValidationError(f"Поле '{name}' должно быть логическим (true/false)")


def _ensure_microstepping(value: Any, name: str) -> int:
    num = _ensure_number(value, name, min_value=1, max_value=256)
    if not num.is_integer() or int(num) not in VALID_MICROSTEPS:
        allowed = ", ".join(str(x) for x in VALID_MICROSTEPS)
        raise ValidationError(f"Поле '{name}' должно быть одним из делителей микрошага: {allowed}")
    return int(num)


def compute_steps_per_mm(step_angle_deg: float, microstepping: int, screw_lead_mm: float) -> float:
    """Расчёт шагов на 1 мм (M92) для винтового шагового двигателя (прямой привод 1:1)."""
    full_steps_per_rev = 360.0 / float(step_angle_deg)
    return round((full_steps_per_rev * int(microstepping)) / float(screw_lead_mm), 4)


def _validate_steps(steps_src: Any, max_step: float, idx: int) -> List[Dict[str, float]]:
    if not isinstance(steps_src, list):
        raise ValidationError(f"axes[{idx}].steps должен быть списком")
    if not 1 <= len(steps_src) <= 6:
        raise ValidationError(f"axes[{idx}].steps должен содержать от 1 до 6 элементов")
    steps: List[Dict[str, float]] = []
    for s_idx, step in enumerate(steps_src):
        if not isinstance(step, dict):
            raise ValidationError(f"axes[{idx}].steps[{s_idx}] должен быть объектом")
        plus = _ensure_number(step.get("plus"), f"axes[{idx}].steps[{s_idx}].plus", min_value=0.0001, max_value=max_step)
        minus = _ensure_number(step.get("minus"), f"axes[{idx}].steps[{s_idx}].minus", min_value=0.0001, max_value=max_step)
        steps.append({"plus": plus, "minus": minus})
    return steps


def _validate_ip_or_host(value: Any) -> str:
    value = str(value).strip()
    if not value:
        raise ValidationError("IP/hostname платы не должен быть пустым")
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            raise ValidationError("IP/hostname платы содержит недопустимые символы")
        return value


def validate_saved_boards(boards_src: Any) -> List[Dict[str, Any]]:
    if not isinstance(boards_src, list):
        raise ValidationError("Поле 'saved_boards' должно быть списком")
    if len(boards_src) > 50:
        raise ValidationError("Сохранено слишком много плат (максимум 50)")
    result: List[Dict[str, Any]] = []
    seen_ids = set()
    for idx, item in enumerate(boards_src):
        if not isinstance(item, dict):
            raise ValidationError(f"saved_boards[{idx}] должен быть объектом")
        board_id = str(item.get("id", "")).strip()
        if not BOARD_ID_RE.fullmatch(board_id):
            raise ValidationError(f"saved_boards[{idx}].id содержит недопустимые символы")
        if board_id in seen_ids:
            raise ValidationError(f"Плата с id '{board_id}' встречается более одного раза")
        seen_ids.add(board_id)
        name = str(item.get("name", "")).strip()
        if not name:
            raise ValidationError(f"saved_boards[{idx}].name не должен быть пустым")
        if len(name) > 80:
            raise ValidationError(f"saved_boards[{idx}].name слишком длинное (максимум 80 символов)")
        ip = _validate_ip_or_host(item.get("ip", ""))
        password = str(item.get("password", ""))
        mock = _ensure_bool(item.get("mock", False), f"saved_boards[{idx}].mock")
        result.append({
            "id": board_id,
            "name": name,
            "ip": ip,
            "password": password,
            "mock": mock,
        })
    return result


def sanitize_saved_board(board: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": board["id"],
        "name": board["name"],
        "ip": board["ip"],
        "mock": bool(board.get("mock", False)),
        "has_password": bool(board.get("password")),
    }


def macros_path_for_board(board_id: str = "default") -> str:
    if board_id == "default":
        return MACROS_PATH
    if not BOARD_ID_RE.fullmatch(board_id):
        raise ValidationError("Некорректный идентификатор вкладки платы")
    return os.path.join(os.path.dirname(MACROS_PATH), f"macros_{board_id}.json")


def validate_config(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValidationError("Конфигурация должна быть JSON-объектом")

    board_src = data.get("board", {}) if isinstance(data.get("board", {}), dict) else {}
    defaults_src = data.get("defaults", {}) if isinstance(data.get("defaults", {}), dict) else {}
    axes_src = data.get("axes", [])
    if not isinstance(axes_src, list):
        raise ValidationError("Поле 'axes' должно быть списком")

    board = dict(DEFAULT_CONFIG["board"])
    board["ip"] = _validate_ip_or_host(board_src.get("ip", board["ip"]))
    board["password"] = str(board_src.get("password", ""))
    board["mock"] = _ensure_bool(board_src.get("mock", board["mock"]), "board.mock")
    board["allow_raw_gcode"] = _ensure_bool(board_src.get("allow_raw_gcode", board["allow_raw_gcode"]), "board.allow_raw_gcode")
    board["bind_host"] = str(board_src.get("bind_host", board["bind_host"]))
    board["port"] = int(_ensure_number(board_src.get("port", board["port"]), "board.port", min_value=1, max_value=65535))
    board["debug"] = _ensure_bool(board_src.get("debug", board["debug"]), "board.debug")
    saved_boards = validate_saved_boards(data.get("saved_boards", []))

    defaults = dict(DEFAULT_CONFIG["defaults"])
    defaults["step_mm"] = _ensure_number(defaults_src.get("step_mm", defaults["step_mm"]), "defaults.step_mm", min_value=0.0001, max_value=100)
    defaults["feedrate_mm_min"] = _ensure_number(defaults_src.get("feedrate_mm_min", defaults["feedrate_mm_min"]), "defaults.feedrate_mm_min", min_value=1, max_value=50000)
    defaults["macro_feedrate_mm_min"] = _ensure_number(defaults_src.get("macro_feedrate_mm_min", defaults["macro_feedrate_mm_min"]), "defaults.macro_feedrate_mm_min", min_value=1, max_value=50000)
    defaults["homing_feedrate_mm_min"] = _ensure_number(defaults_src.get("homing_feedrate_mm_min", defaults["homing_feedrate_mm_min"]), "defaults.homing_feedrate_mm_min", min_value=1, max_value=50000)
    defaults["require_homed_before_motion"] = _ensure_bool(defaults_src.get("require_homed_before_motion", defaults["require_homed_before_motion"]), "defaults.require_homed_before_motion")
    defaults["allow_unverified_homing"] = _ensure_bool(defaults_src.get("allow_unverified_homing", defaults["allow_unverified_homing"]), "defaults.allow_unverified_homing")
    defaults["confirm_macros"] = _ensure_bool(defaults_src.get("confirm_macros", defaults["confirm_macros"]), "defaults.confirm_macros")

    axes: List[Dict[str, Any]] = []
    seen_letters = set()
    for idx, item in enumerate(axes_src):
        if not isinstance(item, dict):
            raise ValidationError(f"axes[{idx}] должен быть объектом")
        letter = str(item.get("letter", "")).strip().upper()
        if not AXIS_RE.fullmatch(letter):
            raise ValidationError(f"axes[{idx}].letter должен быть одной заглавной буквой")
        if letter in seen_letters:
            raise ValidationError(f"Ось '{letter}' встречается более одного раза")
        seen_letters.add(letter)
        step_angle_deg = _ensure_number(
            item.get("step_angle_deg", DEFAULT_STEP_ANGLE_DEG),
            f"axes[{idx}].step_angle_deg",
            min_value=0.05,
            max_value=90.0,
        )
        microstepping = _ensure_microstepping(
            item.get("microstepping", DEFAULT_MICROSTEPPING),
            f"axes[{idx}].microstepping",
        )
        if "screw_lead_mm" not in item and "steps_per_mm" in item:
            explicit_spm = _ensure_number(
                item["steps_per_mm"],
                f"axes[{idx}].steps_per_mm",
                min_value=1.0,
                max_value=100000.0,
            )
            screw_lead_mm = round(((360.0 / step_angle_deg) * microstepping) / explicit_spm, 6)
            screw_lead_mm = _ensure_number(
                screw_lead_mm,
                f"axes[{idx}].screw_lead_mm",
                min_value=0.05,
                max_value=100.0,
            )
            steps_per_mm = round(explicit_spm, 4)
        else:
            screw_lead_mm = _ensure_number(
                item.get("screw_lead_mm", DEFAULT_SCREW_LEAD_MM),
                f"axes[{idx}].screw_lead_mm",
                min_value=0.05,
                max_value=100.0,
            )
            steps_per_mm = compute_steps_per_mm(step_angle_deg, microstepping, screw_lead_mm)
            _ensure_number(steps_per_mm, f"axes[{idx}].steps_per_mm", min_value=1.0, max_value=100000.0)

        axis: Dict[str, Any] = {
            "letter": letter,
            "name": str(item.get("name", letter)).strip(),
            "step_angle_deg": step_angle_deg,
            "microstepping": microstepping,
            "screw_lead_mm": screw_lead_mm,
            "steps_per_mm": steps_per_mm,
            "current_mA": _ensure_number(item.get("current_mA", DEFAULT_CURRENT_MA), f"axes[{idx}].current_mA", min_value=0, max_value=5000),
            "speed_mm_min": _ensure_number(item.get("speed_mm_min", DEFAULT_SPEED_MM_MIN), f"axes[{idx}].speed_mm_min", min_value=1, max_value=50000),
            "acceleration_mm_s2": _ensure_number(item.get("acceleration_mm_s2", DEFAULT_ACCELERATION_MM_S2), f"axes[{idx}].acceleration_mm_s2", min_value=0.1, max_value=10000),
            "jerk_mm_min": _ensure_number(item.get("jerk_mm_min", DEFAULT_JERK_MM_MIN), f"axes[{idx}].jerk_mm_min", min_value=0.1, max_value=10000),
            "max_step_mm": _ensure_number(item.get("max_step_mm", 1.0), f"axes[{idx}].max_step_mm", min_value=0.0001, max_value=1000),
            "allow_absolute": _ensure_bool(item.get("allow_absolute", True), f"axes[{idx}].allow_absolute"),
            "require_homed": _ensure_bool(item.get("require_homed", True), f"axes[{idx}].require_homed"),
            "has_endstop": _ensure_bool(item.get("has_endstop", False), f"axes[{idx}].has_endstop"),
        }
        if "min_position" in item:
            axis["min_position"] = _ensure_number(item["min_position"], f"axes[{idx}].min_position")
        if "max_position" in item:
            axis["max_position"] = _ensure_number(item["max_position"], f"axes[{idx}].max_position")
        if "min_position" in axis and "max_position" in axis and axis["min_position"] > axis["max_position"]:
            raise ValidationError(f"Для оси '{letter}' min_position не может быть больше max_position")
        axis["steps"] = _validate_steps(item.get("steps", DEFAULT_STEPS), axis["max_step_mm"], idx)
        axes.append(axis)

    home_src = defaults_src.get("home_position", {})
    if not isinstance(home_src, dict):
        raise ValidationError("Поле 'defaults.home_position' должно быть объектом")
    home_position: Dict[str, float] = {letter: 0.0 for letter in seen_letters}
    for key, value in home_src.items():
        axis = str(key).strip().upper()
        if axis not in seen_letters:
            raise ValidationError(f"defaults.home_position содержит неизвестную ось '{axis}'")
        home_position[axis] = _ensure_number(value, f"defaults.home_position.{axis}")
    defaults["home_position"] = home_position

    return {"board": board, "saved_boards": saved_boards, "axes": axes, "defaults": defaults}


def validate_macros(data: Any, config: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not isinstance(data, list):
        raise ValidationError("Макросы должны быть списком")
    axis_map = get_axis_map(config)
    seen_names = set()
    result: List[Dict[str, Any]] = []
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValidationError(f"macros[{idx}] должен быть объектом")
        name = str(item.get("name", "")).strip()
        if not name:
            raise ValidationError(f"macros[{idx}].name не должен быть пустым")
        if name in seen_names:
            raise ValidationError(f"Макрос '{name}' встречается более одного раза")
        seen_names.add(name)
        position_src = item.get("position", {})
        if not isinstance(position_src, dict) or not position_src:
            raise ValidationError(f"macros[{idx}].position должен быть непустым объектом")
        position: Dict[str, float] = {}
        for raw_axis, raw_value in position_src.items():
            axis = normalize_axis(raw_axis, config)
            if not axis_map[axis].get("allow_absolute", True):
                raise ValidationError(f"Ось '{axis}' запрещена для абсолютных макросов")
            value = _ensure_number(raw_value, f"macros[{idx}].position.{axis}")
            _validate_position_limits(axis_map[axis], value)
            position[axis] = value
        result.append({"name": name, "position": position})
    return result


def load_config() -> Dict[str, Any]:
    raw = load_json(CONFIG_PATH, DEFAULT_CONFIG)
    config = validate_config(raw)
    if raw != config:
        save_json(CONFIG_PATH, config)
    return config


def load_macros(board_id: str = "default") -> List[Dict[str, Any]]:
    return validate_macros(load_json(macros_path_for_board(board_id), []), load_config())


def get_axis_map(config: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {axis["letter"]: axis for axis in config.get("axes", [])}


def normalize_axis(raw_axis: Any, config: Dict[str, Any]) -> str:
    axis = str(raw_axis).strip().upper()
    if not AXIS_RE.fullmatch(axis):
        raise ValidationError("Ось должна быть одной заглавной буквой")
    axis_map = get_axis_map(config)
    if axis not in axis_map:
        raise ValidationError(f"Ось '{axis}' отсутствует в конфигурации")
    return axis


def _validate_position_limits(axis_cfg: Dict[str, Any], value: float) -> None:
    if "min_position" in axis_cfg and value < axis_cfg["min_position"]:
        raise ValidationError(f"Значение для оси '{axis_cfg['letter']}' меньше min_position")
    if "max_position" in axis_cfg and value > axis_cfg["max_position"]:
        raise ValidationError(f"Значение для оси '{axis_cfg['letter']}' больше max_position")


def _validate_feedrate(axis_map: Dict[str, Dict[str, Any]], axes: Iterable[str], rate: float, label: str) -> None:
    # Проверяем округлённое значение, которое попадёт в G-команду.
    rate = round(rate)
    for axis in axes:
        limit = axis_map[axis].get("speed_mm_min")
        if limit is not None and rate > round(limit):
            raise ValidationError(f"Скорость {label} ({rate:.0f} мм/мин) превышает предел оси '{axis}' ({limit:.0f} мм/мин)")
