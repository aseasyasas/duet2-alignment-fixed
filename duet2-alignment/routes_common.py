"""Общие хелперы запросов, обработчики ошибок и главная страница."""
from __future__ import annotations

from typing import Any, Dict, Optional

from flask import abort, jsonify, request, send_from_directory

from config_store import BOARD_ID_RE, ValidationError
from app_core import app


def get_request_board_id(data: Optional[Dict[str, Any]] = None) -> str:
    """Извлекает и валидирует идентификатор вкладки платы (по умолчанию 'default')."""
    raw = (
        request.headers.get("X-Board-Id")
        or request.args.get("board_id")
        or (data.get("board_id") if isinstance(data, dict) else None)
        or "default"
    )
    board_id = str(raw).strip() or "default"
    if not BOARD_ID_RE.fullmatch(board_id):
        raise ValidationError("Некорректный идентификатор вкладки платы")
    return board_id


def _json_object_body() -> Dict[str, Any]:
    """Читает тело запроса как JSON-объект: 415 для не-JSON, 400 для не-объекта."""
    if not request.is_json:
        abort(415, description="Требуется Content-Type: application/json")
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError("Тело запроса должно быть JSON-объектом")
    return data


def _json_body() -> Any:
    """Читает тело запроса как JSON (объект или список): 415 для не-JSON."""
    if not request.is_json:
        abort(415, description="Требуется Content-Type: application/json")
    return request.get_json(silent=True)


@app.errorhandler(415)
def _handle_unsupported_media_type(error):
    return jsonify({"ok": False, "error": "Требуется Content-Type: application/json"}), 415


@app.before_request
def _reject_cross_origin_mutations():
    """Минимальная защита изменяющих API от cross-site запросов по Origin/Referer."""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    origin = request.headers.get("Origin") or request.headers.get("Referer")
    if not origin:
        return None
    origin_host = origin.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
    request_host = (request.host or "").split(":", 1)[0]
    if origin_host and request_host and origin_host.lower() != request_host.lower():
        return jsonify({"ok": False, "error": "Запрос с недоверенного источника (Origin) отклонён"}), 403
    return None


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(app.static_folder, "icon.svg", mimetype="image/svg+xml")
