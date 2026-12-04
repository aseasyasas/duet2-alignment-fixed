"""Роуты конфигурации, подключения, восстановления и настроек."""
from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List

from flask import jsonify, request

import config_store
import motion
from app_core import app
from config_store import (
    ValidationError, compute_steps_per_mm, get_axis_map, load_config,
    normalize_axis, sanitize_saved_board, save_json, validate_config,
    _ensure_bool, _ensure_microstepping, _ensure_number, _validate_ip_or_host,
)
from duet_client import DuetClient, DuetError
from motion import (
    _ensure_motion_confirmed, _op_lock, ensure_kinematics_applied,
    get_client, reset_client,
)
from routes_common import _json_object_body, get_request_board_id

SAFE_RAW_GCODE_RE = re.compile(r"^(G90|G91|M17|M18|M114)$")


@app.route("/api/config", methods=["GET", "POST"])
def api_config():
    try:
        if request.method == "GET":
            with _op_lock:
                cfg = load_config()
                return jsonify({
                    **cfg,
                    "saved_boards": [sanitize_saved_board(b) for b in cfg.get("saved_boards", [])],
                })
        data = _json_object_body()
        with _op_lock:
            existing = load_config()
            existing_by_id = {b["id"]: b for b in existing.get("saved_boards", [])}
            payload = dict(data)
            if "saved_boards" not in payload:
                payload["saved_boards"] = existing.get("saved_boards", [])
            elif isinstance(payload["saved_boards"], list):
                merged_boards: List[Dict[str, Any]] = []
                for item in payload["saved_boards"]:
                    if isinstance(item, dict) and "password" not in item and item.get("id") in existing_by_id:
                        merged_boards.append({**item, "password": existing_by_id[item["id"]].get("password", "")})
                    else:
                        merged_boards.append(item)
                payload["saved_boards"] = merged_boards
            config = validate_config(payload)
            save_json(config_store.CONFIG_PATH, config)
            reset_client()
            for sid in list(motion._sessions.keys()):
                reset_client(sid)
            return jsonify({"ok": True})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.route("/api/boards", methods=["GET", "POST"])
def api_boards():
    try:
        if request.method == "GET":
            with _op_lock:
                boards = load_config().get("saved_boards", [])
                return jsonify({"ok": True, "boards": [sanitize_saved_board(b) for b in boards]})
        data = _json_object_body()
        with _op_lock:
            config = load_config()
            boards = list(config.get("saved_boards", []))
            raw_id = str(data.get("id") or "").strip()
            board_id = raw_id or f"b_{uuid.uuid4().hex[:8]}"
            existing = next((b for b in boards if b["id"] == board_id), None)
            password = data.get("password")
            if password is None and existing is not None:
                password = existing.get("password", "")
            candidate = {
                "id": board_id,
                "name": data.get("name", ""),
                "ip": data.get("ip", ""),
                "password": "" if password is None else str(password),
                "mock": data.get("mock", False),
            }
            updated_list = [b for b in boards if b["id"] != board_id]
            updated_list.append(candidate)
            new_config = validate_config({**config, "saved_boards": updated_list})
            save_json(config_store.CONFIG_PATH, new_config)
            saved_entry = next(b for b in new_config["saved_boards"] if b["id"] == board_id)
            return jsonify({
                "ok": True,
                "board": sanitize_saved_board(saved_entry),
                "boards": [sanitize_saved_board(b) for b in new_config["saved_boards"]],
            })
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.route("/api/boards/<saved_id>", methods=["DELETE"])
def api_board_delete(saved_id: str):
    try:
        with _op_lock:
            config = load_config()
            boards = list(config.get("saved_boards", []))
            remaining = [b for b in boards if b["id"] != saved_id]
            if len(remaining) == len(boards):
                return jsonify({"ok": False, "error": "Сохранённая плата не найдена"}), 404
            new_config = validate_config({**config, "saved_boards": remaining})
            save_json(config_store.CONFIG_PATH, new_config)
            return jsonify({
                "ok": True,
                "boards": [sanitize_saved_board(b) for b in new_config["saved_boards"]],
            })
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.route("/api/sessions/<board_id>", methods=["DELETE"])
def api_session_delete(board_id: str):
    try:
        motion.drop_session(board_id)
        return jsonify({"ok": True})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.route("/api/connect", methods=["POST"])
def api_connect():
    try:
        data = _json_object_body()
        board_id = get_request_board_id(data)
        session = motion.get_session(board_id)
        with session.lock:
            config = load_config()
            saved_entry = None
            saved_board_id = data.get("saved_board_id")
            if saved_board_id is not None:
                saved_board_id = str(saved_board_id).strip()
                if saved_board_id:
                    saved_entry = next(
                        (b for b in config.get("saved_boards", []) if b["id"] == saved_board_id),
                        None,
                    )
                    if saved_entry is None:
                        return jsonify({"ok": False, "error": "Сохранённая плата не найдена"}), 404

            board = dict(config["board"])
            default_ip = saved_entry["ip"] if saved_entry is not None else board["ip"]
            default_mock = saved_entry["mock"] if saved_entry is not None else board["mock"]
            default_pw = saved_entry.get("password", "") if saved_entry is not None else board.get("password", "")

            ip = _validate_ip_or_host(data.get("ip", default_ip))
            use_mock = _ensure_bool(data.get("mock", default_mock), "mock")
            req_pw = data.get("password")
            if req_pw is not None and str(req_pw) != "":
                password = str(req_pw)
            elif saved_entry is not None:
                password = default_pw
            elif req_pw is not None:
                password = ""
            else:
                password = default_pw

            save_connection = board_id == "default" and ("mock" in data or "password" in data)
            if save_connection:
                board.update(ip=ip, mock=use_mock, password=password)
                config = validate_config({**config, "board": board})
                board = config["board"]

            reset_client(board_id)
            if use_mock:
                client = motion.MockDuetClient()
            else:
                client = DuetClient(ip, password)
            major = client.connect()
            session.client = client
            ensure_kinematics_applied(client, config, board_id)
            if save_connection:
                save_json(config_store.CONFIG_PATH, config)
            return jsonify({"ok": True, "board_id": board_id, "mock": use_mock, "firmware": major})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except DuetError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.route("/api/recover", methods=["POST"])
def api_recover():
    """Явное восстановление после неподтверждённого движения/сбоя (BLOCKER-2).

    Требует подтверждения оператора; выполняет жёсткую проверку: принудительный
    G90 + чтение позиции. Только при успехе снимает motion_unconfirmed/inconsistent.
    """
    try:
        data = _json_object_body()
        confirm = _ensure_bool(data.get("confirm", False), "confirm")
        if not confirm:
            return jsonify({"ok": False, "error": "Для восстановления требуется подтверждение (confirm=true)"}), 409
        board_id = get_request_board_id(data)
        session = motion.get_session(board_id)
        with session.lock:
            client = get_client(board_id)
            motion.ensure_recovery_target(client, board_id)
            client.recover()
            client.kinematics_applied = False
            motion.clear_unresolved_motion_state(board_id)
            return jsonify({"ok": True})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except DuetError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.route("/api/gcode", methods=["POST"])
def api_gcode():
    try:
        data = _json_object_body()
        board_id = get_request_board_id(data)
        session = motion.get_session(board_id)
        with session.lock:
            config = load_config()
            if not config["board"].get("allow_raw_gcode", False):
                return jsonify({"ok": False, "error": "Raw G-code endpoint отключён в конфигурации"}), 403
            code = str(data.get("code", "")).strip().upper()
            if not SAFE_RAW_GCODE_RE.fullmatch(code):
                raise ValidationError("Разрешены только безопасные одиночные команды: G90, G91, M17, M18, M114")
            client = get_client(board_id)
            _ensure_motion_confirmed(client, board_id)
            try:
                client.send_gcode(code)
            finally:
                if code == "M18":
                    session.manual_reference.clear()
            return jsonify({"ok": True})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except DuetError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502


@app.route("/api/settings/apply", methods=["POST"])
def api_settings_apply():
    try:
        data = _json_object_body()
        board_id = get_request_board_id(data)
        session = motion.get_session(board_id)
        with session.lock:
            config = load_config()
            axis_map = get_axis_map(config)

            microsteps: Dict[str, int] = {}
            microsteps_src = data.get("microsteps", {})
            if not isinstance(microsteps_src, dict):
                raise ValidationError("Поле 'microsteps' должно быть объектом")
            for raw_axis, raw_value in microsteps_src.items():
                axis = normalize_axis(raw_axis, config)
                microsteps[axis] = _ensure_microstepping(raw_value, f"microsteps.{axis}")

            steps_per_mm: Dict[str, float] = {}
            screw_leads_src = data.get("screw_leads", {})
            if not isinstance(screw_leads_src, dict):
                raise ValidationError("Поле 'screw_leads' должно быть объектом")
            for raw_axis, raw_value in screw_leads_src.items():
                axis = normalize_axis(raw_axis, config)
                lead = _ensure_number(raw_value, f"screw_leads.{axis}", min_value=0.05, max_value=100.0)
                ms = microsteps.get(axis, int(axis_map[axis]["microstepping"]))
                spm = compute_steps_per_mm(axis_map[axis]["step_angle_deg"], ms, lead)
                steps_per_mm[axis] = _ensure_number(spm, f"steps_per_mm.{axis}", min_value=1.0, max_value=100000.0)

            steps_src = data.get("steps_per_mm", {})
            if not isinstance(steps_src, dict):
                raise ValidationError("Поле 'steps_per_mm' должно быть объектом")
            for raw_axis, raw_value in steps_src.items():
                axis = normalize_axis(raw_axis, config)
                steps_per_mm[axis] = _ensure_number(raw_value, f"steps_per_mm.{axis}", min_value=1.0, max_value=100000.0)

            # Если меняется микрошаг без явного steps_per_mm, пересчитываем M92 под новый микрошаг,
            # чтобы автоматическое масштабирование RRF не сбило геометрию винта.
            for axis, ms in microsteps.items():
                if axis not in steps_per_mm:
                    ax_cfg = axis_map[axis]
                    steps_per_mm[axis] = compute_steps_per_mm(
                        ax_cfg["step_angle_deg"], ms, ax_cfg["screw_lead_mm"]
                    )

            currents: Dict[str, float] = {}
            currents_src = data.get("currents", {})
            if not isinstance(currents_src, dict):
                raise ValidationError("Поле 'currents' должно быть объектом")
            for raw_axis, raw_value in currents_src.items():
                axis = normalize_axis(raw_axis, config)
                currents[axis] = _ensure_number(raw_value, f"currents.{axis}", min_value=0, max_value=5000)

            speeds: Dict[str, float] = {}
            speeds_src = data.get("speeds", {})
            if not isinstance(speeds_src, dict):
                raise ValidationError("Поле 'speeds' должно быть объектом")
            for raw_axis, raw_value in speeds_src.items():
                axis = normalize_axis(raw_axis, config)
                speed = _ensure_number(raw_value, f"speeds.{axis}", min_value=1, max_value=50000)
                if speed > axis_map[axis]["speed_mm_min"]:
                    raise ValidationError(f"Скорость для оси '{axis}' превышает разрешённую {axis_map[axis]['speed_mm_min']} мм/мин")
                speeds[axis] = speed

            accelerations: Dict[str, float] = {}
            accel_src = data.get("accelerations", {})
            if not isinstance(accel_src, dict):
                raise ValidationError("Поле 'accelerations' должно быть объектом")
            for raw_axis, raw_value in accel_src.items():
                axis = normalize_axis(raw_axis, config)
                accelerations[axis] = _ensure_number(raw_value, f"accelerations.{axis}", min_value=0.1, max_value=10000)

            jerks: Dict[str, float] = {}
            jerks_src = data.get("jerks", {})
            if not isinstance(jerks_src, dict):
                raise ValidationError("Поле 'jerks' должно быть объектом")
            for raw_axis, raw_value in jerks_src.items():
                axis = normalize_axis(raw_axis, config)
                jerks[axis] = _ensure_number(raw_value, f"jerks.{axis}", min_value=0.1, max_value=10000)

            client = get_client(board_id)
            _ensure_motion_confirmed(client, board_id)
            if microsteps:
                client.set_microstepping(microsteps)
            if steps_per_mm:
                client.set_steps_per_mm(steps_per_mm)
            if currents:
                try:
                    client.set_currents(currents)
                finally:
                    for axis, value in currents.items():
                        # Serialized current is int(value), so fractional values below 1
                        # also disable holding torque.
                        if int(value) == 0:
                            session.manual_reference.discard(axis)
            if speeds:
                client.set_speeds(speeds)
            if accelerations:
                client.set_accelerations(accelerations)
            if jerks:
                client.set_jerks(jerks)
            return jsonify({"ok": True})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except DuetError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502
