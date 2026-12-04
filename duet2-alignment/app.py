"""Точка входа Flask-приложения: создание app, регистрация роутов, запуск.

Сервер Flask проксирует HTTP-запросы к плате Duet, хранит настройки и макросы
и отдаёт веб-интерфейс. Все операции с платой сериализуются одной глобальной
блокировкой, чтобы последовательности G91→G1→G90 не перемешивались.
"""

from __future__ import annotations

from app_core import app

# Импорт модулей регистрирует роуты и обработчики на app.
import routes_common  # noqa: E402,F401
import routes_config  # noqa: E402,F401
import routes_motion  # noqa: E402,F401
import routes_macros  # noqa: E402,F401

# Re-export для обратной совместимости с тестами и внешним кодом.
from config_store import (  # noqa: E402,F401
    BOARD_ID_RE, CONFIG_PATH, MACROS_PATH, DEFAULT_CONFIG, DEFAULT_STEPS,
    VALID_MICROSTEPS, ValidationError, compute_steps_per_mm,
    load_config, load_json, load_macros, macros_path_for_board,
    sanitize_saved_board, save_json, validate_config, validate_macros,
    validate_saved_boards, get_axis_map, normalize_axis,
    _ensure_bool, _ensure_microstepping, _ensure_number,
)
from motion import (  # noqa: E402,F401
    _op_lock, _position_cache, _position_cache_valid, _manual_reference,
    get_client, reset_client, _ensure_motion_confirmed, _run_motion_sequence,
    _build_absolute_move, _home_commands, ensure_homing_allowed,
    ensure_kinematics_applied, _validate_relative_target,
)


if __name__ == "__main__":
    config = load_config()
    board = config["board"]
    if board["bind_host"] not in ("127.0.0.1", "localhost", "::1"):
        print(
            f"ВНИМАНИЕ: сервер слушает {board['bind_host']}:{board['port']} без проверки API-ключа. "
            "Ограничьте доступ файрволом или настройте Origin/пароль."
        )
    app.run(host=board["bind_host"], port=board["port"], debug=board["debug"])
