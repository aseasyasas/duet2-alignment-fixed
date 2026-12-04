"""Роуты движения, позиции, хоуминга и выключения."""
from __future__ import annotations

import math
from typing import Any, Dict

from flask import jsonify, request

import config_store
import motion
from app_core import app
from config_store import (
    ValidationError, get_axis_map, load_config,
    load_macros, macros_path_for_board, normalize_axis, save_json,
    _ensure_bool, _ensure_number,
)
from duet_client import DuetError
from motion import (
    _build_absolute_move, _ensure_motion_confirmed, _home_commands,
    _run_motion_sequence, _validate_relative_target,
    ensure_homing_allowed, ensure_kinematics_applied, get_client,
)
from routes_common import _json_object_body, get_request_board_id


@app.route("/api/move", methods=["POST"])
def api_move():
    try:
        data = _json_object_body()
        board_id = get_request_board_id(data)
        session = motion.get_session(board_id)
        with session.lock:
            config = load_config()
            axis = normalize_axis(data.get("axis"), config)
            direction = _ensure_number(data.get("direction", 1), "direction")
            if direction not in (-1.0, 1.0):
                raise ValidationError("direction должен быть равен 1 или -1")
            step = _ensure_number(data.get("step", config["defaults"]["step_mm"]), "step", min_value=0.0001)
            axis_cfg = get_axis_map(config)[axis]
            if step > axis_cfg["max_step_mm"]:
                raise ValidationError(f"Шаг для оси '{axis}' превышает max_step_mm={axis_cfg['max_step_mm']}")
            # Команда будет округлена до 4 знаков, поэтому проверяем фактическое значение.
            commanded_step = round(direction * step, 4)
            if abs(commanded_step) > axis_cfg["max_step_mm"] + 1e-9:
                raise ValidationError(f"Отправляемый шаг {commanded_step:.4f} превышает max_step_mm={axis_cfg['max_step_mm']}")
            feedrate = _ensure_number(data.get("feedrate", config["defaults"]["feedrate_mm_min"]), "feedrate", min_value=1)
            if feedrate > axis_cfg["speed_mm_min"]:
                raise ValidationError(f"Скорость для оси '{axis}' превышает разрешённую {axis_cfg['speed_mm_min']} мм/мин")
            commanded_feedrate = round(feedrate)
            if commanded_feedrate > axis_cfg["speed_mm_min"] + 1e-9:
                raise ValidationError(f"Отправляемая скорость {commanded_feedrate:.0f} превышает предел оси '{axis}' {axis_cfg['speed_mm_min']:.0f} мм/мин")
            client = get_client(board_id)
            _ensure_motion_confirmed(client, board_id)
            ensure_homing_allowed(client, config, [axis], board_id=board_id)
            ensure_kinematics_applied(client, config, board_id)
            pos = client.get_position()
            _validate_relative_target(axis_cfg, pos, axis, commanded_step)
            commands = ["G91", f"G1 {axis}{commanded_step:.4f} F{commanded_feedrate:.0f}", "G90"]
            _run_motion_sequence(client, commands)
            return jsonify({"ok": True, "commands": commands})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except DuetError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.route("/api/position")
def api_position():
    try:
        board_id = get_request_board_id()
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    session = motion.get_session(board_id)
    try:
        with session.lock:
            pos = get_client(board_id).get_position()
            session.position_cache.clear()
            session.position_cache.update(pos)
            session.position_cache_valid = True
            return jsonify({"ok": True, "position": dict(session.position_cache), "stale": False})
    except DuetError as exc:
        with session.lock:
            cached = dict(session.position_cache) if session.position_cache_valid else {}
            stale = session.position_cache_valid
        return jsonify({"ok": False, "error": str(exc), "position": cached, "stale": stale}), 502


@app.route("/api/home", methods=["POST"])
def api_home():
    """Хоуминг: G28 для осей с концевиками, goto сохранённой позиции для остальных."""
    try:
        data = _json_object_body()
        board_id = get_request_board_id(data)
        session = motion.get_session(board_id)
        with session.lock:
            config = load_config()
            requested = data.get("axes") if isinstance(data.get("axes"), list) else list(get_axis_map(config).keys())
            client = get_client(board_id)
            _ensure_motion_confirmed(client, board_id)
            commands, endstop_axes, goto_axes = _home_commands(config, requested, client, board_id=board_id)
            ensure_kinematics_applied(client, config, board_id)
            _run_motion_sequence(client, commands)
            return jsonify({"ok": True, "commands": commands, "endstop_axes": endstop_axes, "goto_axes": goto_axes})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except DuetError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.route("/api/set_position", methods=["POST"])
def api_set_position():
    """Ручная установка опоры/текущей позиции для осей БЕЗ концевика (G92, BLOCKER-4).

    Тело: {"confirm": true, "positions": {"X": 0.0}} или {"confirm": true, "axes": ["X"]}.
    G92 задаёт координату без движения и без homed-флага; опора хранится в памяти
    и сбрасывается при переподключении/перезапуске.
    """
    try:
        data = _json_object_body()
        confirm = _ensure_bool(data.get("confirm", False), "confirm")
        if not confirm:
            return jsonify({"ok": False, "error": "Для задания нулевой точки требуется подтверждение (confirm=true)"}), 409
        board_id = get_request_board_id(data)
        session = motion.get_session(board_id)
        with session.lock:
            config = load_config()
            axis_map = get_axis_map(config)
            positions: Dict[str, float] = {}
            positions_src = data.get("positions")
            axes_src = data.get("axes")
            if isinstance(positions_src, dict):
                for raw_axis, raw_value in positions_src.items():
                    axis = normalize_axis(raw_axis, config)
                    if axis_map[axis].get("has_endstop", False):
                        raise ValidationError(f"Ось '{axis}' имеет концевик — используйте команду Home (G28)")
                    positions[axis] = _ensure_number(raw_value, f"positions.{axis}")
            elif isinstance(axes_src, list):
                for raw_axis in axes_src:
                    axis = normalize_axis(raw_axis, config)
                    if axis_map[axis].get("has_endstop", False):
                        raise ValidationError(f"Ось '{axis}' имеет концевик — используйте команду Home (G28)")
                    positions[axis] = 0.0
            else:
                raise ValidationError("Укажите 'positions' (объект ось->значение) или 'axes' (список осей для нуля)")
            client = get_client(board_id)
            _ensure_motion_confirmed(client, board_id)
            ensure_kinematics_applied(client, config, board_id)
            for axis, value in positions.items():
                client.send_gcode(f"G92 {axis}{value:.4f}")
            session.manual_reference.update(positions.keys())
            return jsonify({"ok": True, "positions": positions})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except DuetError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.route("/api/shutdown", methods=["POST"])
def api_shutdown():
    """Подготовка к выключению платы: вернуть в начальную точку или запомнить текущую позицию."""
    try:
        data = _json_object_body()
        mode = str(data.get("mode", "")).strip()
        if mode not in ("go_home", "keep_position"):
            raise ValidationError("mode должен быть 'go_home' или 'keep_position'")
        board_id = get_request_board_id(data)
        session = motion.get_session(board_id)
        with session.lock:
            config = load_config()
            client = get_client(board_id)
            _ensure_motion_confirmed(client, board_id)
            if mode == "go_home":
                commands, _, _ = _home_commands(config, list(get_axis_map(config).keys()), client, board_id=board_id)
                commands.append("M18")
                try:
                    ensure_kinematics_applied(client, config, board_id)
                    _run_motion_sequence(client, commands)
                finally:
                    session.manual_reference.clear()
                return jsonify({"ok": True, "mode": mode, "commands": commands})
            # keep_position: свежий полный набор координат обязателен, затем M18.
            axis_map = get_axis_map(config)
            position = client.get_position()
            new_home: Dict[str, float] = {}
            for axis in axis_map:
                if axis not in position:
                    raise DuetError(f"Нет координаты оси '{axis}' — сохранение новой начальной точки отменено")
                value = position[axis]
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)):
                    raise DuetError(f"Координата оси '{axis}' некорректна — сохранение отменено")
                new_home[axis] = float(value)
            old_home = dict(config["defaults"].get("home_position", {}))
            macros_file = macros_path_for_board(board_id)
            original_macros = load_macros(board_id)
            macros = [m for m in original_macros if m.get("name") != "предыдущая начальная точка"]
            if old_home:
                macros.append({"name": "предыдущая начальная точка", "position": old_home})
            save_json(macros_file, macros)
            if board_id == "default":
                config["defaults"]["home_position"] = new_home
                save_json(config_store.CONFIG_PATH, config)
            try:
                client.motors_off()
            except DuetError:
                # Откат при частичном сбое.
                save_json(macros_file, original_macros)
                if board_id == "default":
                    config["defaults"]["home_position"] = old_home
                    save_json(config_store.CONFIG_PATH, config)
                raise
            finally:
                session.manual_reference.clear()
            return jsonify({"ok": True, "mode": mode, "new_home": new_home, "previous_home_macro": "предыдущая начальная точка"})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except DuetError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502
