"""Роуты управления макросами."""
from __future__ import annotations

from typing import Any, Dict

from flask import jsonify, request

import config_store
import motion
from app_core import app
from config_store import (
    ValidationError, get_axis_map, load_config, load_macros,
    macros_path_for_board, save_json, validate_macros, _ensure_bool,
    _validate_feedrate,
)
from duet_client import DuetError
from motion import (
    _build_absolute_move, _ensure_motion_confirmed,
    _run_motion_sequence, ensure_homing_allowed,
    ensure_kinematics_applied, get_client,
)
from routes_common import _json_body, _json_object_body, get_request_board_id


@app.route("/api/macros", methods=["GET", "POST"])
def api_macros():
    try:
        if request.method == "GET":
            board_id = get_request_board_id()
            session = motion.get_session(board_id)
            with session.lock:
                return jsonify(load_macros(board_id))
        data = _json_body()
        board_id = get_request_board_id()
        session = motion.get_session(board_id)
        with session.lock:
            config = load_config()
            macros = validate_macros(data, config)
            save_json(macros_path_for_board(board_id), macros)
            return jsonify({"ok": True})
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@app.route("/api/macros/run", methods=["POST"])
def api_macro_run():
    try:
        data = _json_object_body()
        board_id = get_request_board_id(data)
        name = str(data.get("name", "")).strip()
        confirm = _ensure_bool(data.get("confirm", False), "confirm")
        session = motion.get_session(board_id)
        with session.lock:
            config = load_config()
            macros = load_macros(board_id)
            for macro in macros:
                if macro["name"] == name:
                    if config["defaults"].get("confirm_macros", True) and not confirm:
                        return jsonify({"ok": False, "error": "Для запуска макроса требуется подтверждение"}), 409
                    axes = list(macro["position"].keys())
                    client = get_client(board_id)
                    _ensure_motion_confirmed(client, board_id)
                    ensure_homing_allowed(client, config, axes, board_id=board_id)
                    ensure_kinematics_applied(client, config, board_id)
                    client.get_position()
                    _validate_feedrate(get_axis_map(config), axes, config["defaults"]["macro_feedrate_mm_min"], "макроса")
                    commands = _build_absolute_move(macro["position"], config, check_limits=True)
                    _run_motion_sequence(client, commands)
                    return jsonify({"ok": True, "commands": commands})
            return jsonify({"ok": False, "error": "Макрос не найден"}), 404
    except ValidationError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except DuetError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502
