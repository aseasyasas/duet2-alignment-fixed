"""Регрессионные тесты безопасного поведения (настоящий Flask test_client).

Тесты изолированы: CONFIG_PATH/MACROS_PATH переопределяются на временные
каталоги, поэтому реальные config.json/macros.json не затрагиваются.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest

import requests

import app as app_module
import config_store
import motion
from app import app
from duet_client import DuetClient, DuetError


class FakeResponse:
    def __init__(self, status_code=200, text="", json_data=None):
        self.status_code = status_code
        self.text = text
        self._json = json_data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._json


class FakeSession:
    """Подставная requests.Session: фиксирует запросы и возвращает заданные ответы."""

    def __init__(self, handler=None):
        self.handler = handler
        self.requests = []

    def request(self, method, url, **kwargs):
        self.requests.append((method, url, kwargs))
        if self.handler is not None:
            return self.handler(method, url, kwargs)
        return FakeResponse()


class BaseAppTest(unittest.TestCase):
    """База: временные CONFIG_PATH/MACROS_PATH, сброс клиента и кэша."""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_config = config_store.CONFIG_PATH
        self._orig_macros = config_store.MACROS_PATH
        config_store.CONFIG_PATH = os.path.join(self._tmpdir.name, "config.json")
        config_store.MACROS_PATH = os.path.join(self._tmpdir.name, "macros.json")
        app_module.save_json(config_store.CONFIG_PATH, self.make_config())
        app_module.save_json(config_store.MACROS_PATH, [])
        app_module.reset_client()
        motion._sessions.clear()
        motion._position_cache.clear()
        motion._position_cache_valid = False
        motion._unresolved_motion_required = False
        self.client = app.test_client()

    def tearDown(self):
        app_module.reset_client()
        motion._sessions.clear()
        motion._position_cache.clear()
        motion._position_cache_valid = False
        motion._unresolved_motion_required = False
        config_store.CONFIG_PATH = self._orig_config
        config_store.MACROS_PATH = self._orig_macros
        self._tmpdir.cleanup()

    @staticmethod
    def _axis(letter, **kw):
        axis = {
            "letter": letter,
            "name": letter,
            "current_mA": 1000.0,
            "speed_mm_min": 600.0,
            "max_step_mm": 1.0,
            "allow_absolute": True,
            "require_homed": True,
            "has_endstop": False,
            "steps": [{"plus": 0.1, "minus": 0.1}],
        }
        axis.update(kw)
        return axis

    @staticmethod
    def make_config(axes=None, defaults=None):
        cfg = json.loads(json.dumps(app_module.DEFAULT_CONFIG))
        cfg["board"]["mock"] = True
        cfg["axes"] = axes if axes is not None else [
            BaseAppTest._axis("X"), BaseAppTest._axis("Y"), BaseAppTest._axis("Z"),
        ]
        cfg["defaults"]["home_position"] = {a["letter"]: 0.0 for a in cfg["axes"]}
        if defaults:
            cfg["defaults"].update(defaults)
        return cfg

    def _set_reference(self, *axes, positions=None):
        """Ручная установка опоры для осей без концевика (POST /api/set_position)."""
        body = {"confirm": True}
        if positions is not None:
            body["positions"] = positions
        else:
            body["axes"] = list(axes)
        r = self.client.post("/api/set_position", json=body)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return r


def _move_body(**overrides):
    body = {"axis": "X", "direction": 1, "step": 0.1, "feedrate": 100}
    body.update(overrides)
    return body


class AppRegressionTests(BaseAppTest):
    def test_01_control_normal_jog(self):
        self._set_reference("X")
        r = self.client.post("/api/move", json=_move_body(step=0.5))
        self.assertEqual(r.status_code, 200)
        pos = self.client.get("/api/position").get_json()["position"]
        self.assertAlmostEqual(pos["X"], 0.5, places=6)

    def test_02_oversize_step_rejected(self):
        r = self.client.post("/api/move", json=_move_body(step=5.0))
        self.assertEqual(r.status_code, 400)

    def test_05_firmware_error_returns_502(self):
        app_module.reset_client()
        mock = app_module.get_client()
        mock.firmware_error = "Error: Must home axes first"
        self._set_reference("X")
        r = self.client.post("/api/move", json=_move_body(step=0.5))
        self.assertEqual(r.status_code, 502)

    def test_06_relative_move_respects_limits(self):
        cfg = self.make_config(axes=[self._axis("X", max_position=1.0)])
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        self._set_reference(positions={"X": 0.9})
        r = self.client.post("/api/move", json=_move_body(step=0.5))
        self.assertEqual(r.status_code, 400)

    def test_07_goto_outside_limits_rejected(self):
        cfg = self.make_config(axes=[self._axis("X", has_endstop=False, max_position=1.0)])
        cfg["defaults"]["home_position"] = {"X": 20.0}
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        self._set_reference("X")
        r = self.client.post("/api/home", json={})
        self.assertEqual(r.status_code, 400)

    def test_08_incomplete_position_keep_position_rejected(self):
        app_module.reset_client()
        mock = app_module.get_client()
        mock.get_position = lambda: {"X": 4.0}
        before_macros = app_module.load_json(config_store.MACROS_PATH, [])
        before_config = app_module.load_json(config_store.CONFIG_PATH, {})
        r = self.client.post("/api/shutdown", json={"mode": "keep_position"})
        self.assertEqual(r.status_code, 502)
        self.assertEqual(app_module.load_json(config_store.MACROS_PATH, []), before_macros)
        self.assertEqual(app_module.load_json(config_store.CONFIG_PATH, {}), before_config)

    def test_09_nan_inf_rejected(self):
        r = self.client.post("/api/move", json=_move_body(step="NaN"))
        self.assertEqual(r.status_code, 400)
        with self.assertRaises(app_module.ValidationError):
            app_module._ensure_number(float("inf"), "x")
        with self.assertRaises(app_module.ValidationError):
            app_module._ensure_number(float("nan"), "x")

    def test_10_empty_homed_set_blocks_even_with_allow_unverified(self):
        cfg = self.make_config(axes=[self._axis("X", has_endstop=True)], defaults={"allow_unverified_homing": True})
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        mock = app_module.get_client()
        mock.homed = set()  # достоверно «ни одна ось не homed»
        mock.homed_unknown = False
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 400)

    def test_10b_unknown_homed_allowed_with_allow_unverified(self):
        cfg = self.make_config(axes=[self._axis("X", has_endstop=True)], defaults={"allow_unverified_homing": True})
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        mock = app_module.get_client()
        mock.homed_unknown = True  # None — статус неизвестен
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 200)

    def test_15_overlapping_jogs_serialized(self):
        self._set_reference(positions={"X": 10.0})
        mock = app_module.get_client()
        barrier = threading.Barrier(3)
        statuses = []

        def do_move():
            c = app.test_client()
            barrier.wait()
            r = c.post("/api/move", json=_move_body(step=0.5))
            statuses.append(r.status_code)

        threads = [threading.Thread(target=do_move) for _ in range(2)]
        for t in threads:
            t.start()
        barrier.wait()
        for t in threads:
            t.join()
        self.assertEqual(sorted(statuses), [200, 200])
        self.assertAlmostEqual(mock.position["X"], 11.0, places=6)

    def test_16_failure_on_g1_restores_g90(self):
        self._set_reference("X")
        mock = app_module.get_client()

        def failing_send(code):
            line = code.strip()
            mock.log.append(line)
            if line == "G91":
                mock.relative = True
            elif line == "G90":
                mock.relative = False
            elif line.startswith("G1"):
                raise DuetError("Error: boom")

        mock.send_gcode = failing_send
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 502)
        self.assertFalse(mock.relative)
        self.assertIn("G90", mock.log)

    def test_blocker2_unconfirmed_blocks_motion_until_recover(self):
        self._set_reference("X")
        mock = app_module.get_client()
        mock.motion_unconfirmed = True
        # движение заблокировано, пока не подтверждено
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 502)
        self.assertIn("восстановление", r.get_json()["error"])
        # восстановление без подтверждения — 409
        r = self.client.post("/api/recover", json={})
        self.assertEqual(r.status_code, 409)
        self.assertTrue(mock.motion_unconfirmed)
        # явное восстановление с подтверждением снимает флаг
        r = self.client.post("/api/recover", json={"confirm": True})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(mock.motion_unconfirmed)
        # движение снова работает
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 200)

    def test_18_goto_without_reference_rejected(self):
        cfg = self.make_config(axes=[self._axis("X", has_endstop=False)])
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        mock = app_module.get_client()
        # goto сохранённой позиции без установленной опоры отклоняется
        r_home = self.client.post("/api/home", json={})
        self.assertEqual(r_home.status_code, 400)
        self.assertEqual(mock.homed, set())
        r_move = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r_move.status_code, 400)

    def test_19_restart_blocks_motion_without_reference(self):
        self._set_reference("X")
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 200)
        # перезапуск/переподключение сбрасывает ручную опору
        app_module.reset_client()
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 400)

    def test_20_cache_cleared_and_stale_on_reconnect(self):
        app_module.reset_client()
        mock = app_module.get_client()
        mock.position = {"X": 0.0, "Y": 8.0, "Z": 9.0}
        r = self.client.get("/api/position")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["position"], {"X": 0.0, "Y": 8.0, "Z": 9.0})
        app_module.reset_client()
        mock2 = app_module.get_client()
        mock2.position = {"X": 0.0}
        r = self.client.get("/api/position")
        self.assertEqual(r.get_json()["position"], {"X": 0.0})
        mock2.position = {"X": 5.0}
        self.client.get("/api/position")

        def boom():
            raise DuetError("no reply")

        mock2.get_position = boom
        r = self.client.get("/api/position")
        data = r.get_json()
        self.assertEqual(r.status_code, 502)
        self.assertTrue(data["stale"])
        self.assertEqual(data["position"], {"X": 5.0})

    def test_21_bad_axis_and_no_reference_rejected(self):
        r = self.client.post("/api/move", json=_move_body(axis="X M18"))
        self.assertEqual(r.status_code, 400)
        # без установленной опоры движение оси без концевика отклоняется
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 400)

    def test_22_home_uses_homing_feedrate(self):
        cfg = self.make_config(axes=[self._axis("X", has_endstop=False)])
        cfg["defaults"]["homing_feedrate_mm_min"] = 50
        cfg["defaults"]["macro_feedrate_mm_min"] = 600
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        self._set_reference("X")
        mock = app_module.get_client()
        r = self.client.post("/api/home", json={})
        self.assertEqual(r.status_code, 200)
        log_text = " ".join(mock.log)
        self.assertIn("F50", log_text)
        self.assertNotIn("F600", log_text)

    def test_set_position_manual_reference(self):
        # без подтверждения — 409
        r = self.client.post("/api/set_position", json={"axes": ["X"]})
        self.assertEqual(r.status_code, 409)
        # ось с концевиком нельзя задавать через G92
        cfg = self.make_config(axes=[self._axis("X", has_endstop=True)])
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        r = self.client.post("/api/set_position", json={"confirm": True, "axes": ["X"]})
        self.assertEqual(r.status_code, 400)
        # ось без концевика — 200, G92 отправлен, опора установлена
        cfg = self.make_config(axes=[self._axis("X", has_endstop=False)])
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        r = self.client.post("/api/set_position", json={"confirm": True, "axes": ["X"]})
        self.assertEqual(r.status_code, 200)
        mock = app_module.get_client()
        self.assertIn("G92", " ".join(mock.log))
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 200)

    def test_manual_reference_invalidated_after_shutdown(self):
        cfg = self.make_config(axes=[self._axis("X", has_endstop=False)])
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        self._set_reference("X")
        mock = app_module.get_client()
        mock.position = {"X": 1.0}
        r = self.client.post("/api/shutdown", json={"mode": "keep_position"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(motion._manual_reference)
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 400)

    def test_fractional_current_invalidates_reference(self):
        cfg = self.make_config(axes=[self._axis("X", has_endstop=False), self._axis("Y", has_endstop=False)])
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        self._set_reference("X", "Y")
        self.assertIn("X", motion._manual_reference)
        self.assertIn("Y", motion._manual_reference)
        r = self.client.post("/api/settings/apply", json={"currents": {"X": 0.5, "Y": 1000.0}})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertNotIn("X", motion._manual_reference)
        self.assertIn("Y", motion._manual_reference)
        # Axis without reference should now be blocked.
        r = self.client.post("/api/move", json=_move_body(axis="X", step=0.1))
        self.assertEqual(r.status_code, 400)
        # Axis with reference still allowed.
        r = self.client.post("/api/move", json=_move_body(axis="Y", step=0.1))
        self.assertEqual(r.status_code, 200)

    def test_recovery_on_mock_cannot_clear_real_board_failure(self):
        controller = DuetClient("127.0.0.1")
        controller.motion_unconfirmed = True
        motion._client = controller
        app_module.reset_client()
        response = self.client.post("/api/recover", json={"confirm": True})
        self.assertEqual(response.status_code, 502)
        self.assertTrue(motion._unresolved_motion_required)

    def test_connect_persists_selected_board(self):
        before = self.client.get("/api/config").get_json()
        response = self.client.post("/api/connect", json={"ip": "127.0.0.1", "mock": True, "password": ""})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["mock"])
        after = self.client.get("/api/config").get_json()
        self.assertEqual(after["board"]["ip"], "127.0.0.1")
        self.assertEqual(after["axes"], before["axes"])

    def test_reconnect_preserves_unresolved_motion_state(self):
        cfg = self.make_config(axes=[self._axis("X", has_endstop=False)])
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        self._set_reference("X")
        mock = app_module.get_client()
        mock.motion_unconfirmed = True
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 502)
        # Имитация переподключения: reset_client должен сохранить требование recover.
        app_module.reset_client()
        motion._position_cache.clear()
        r = self.client.post("/api/set_position", json={"confirm": True, "axes": ["X"]})
        self.assertEqual(r.status_code, 502)
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 502)
        # Успешное восстановление снимает глобальное требование.
        r = self.client.post("/api/recover", json={"confirm": True})
        self.assertEqual(r.status_code, 200)
        self._set_reference("X")
        r = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r.status_code, 200)


class DuetClientProtocolTests(unittest.TestCase):
    def test_web_page_is_not_a_controller(self):
        client = DuetClient("local", session=FakeSession(lambda *_: FakeResponse(text="<html>ok</html>")))
        with self.assertRaises(DuetError):
            client.connect()
        self.assertIsNone(client.protocol)

    def test_rr_login_rejection(self):
        for err in (1, 2):
            session = FakeSession(lambda *_: FakeResponse(text=json.dumps({"err": err})))
            client = DuetClient("local", password="test", session=session)
            with self.assertRaises(DuetError):
                client.connect()
            self.assertEqual(len(session.requests), 1)

    def test_authenticated_rr_model_envelope(self):
        login = False
        model = {"boards": [{"firmwareVersion": "3.5.1"}],
                 "move": {"axes": [{"letter": "U", "userPosition": 1.25, "homed": True}]}}
        def handler(method, url, kwargs):
            nonlocal login
            if url.endswith("/rr_connect"):
                login = True
                return FakeResponse(text='{"err":0}')
            if not login:
                return FakeResponse(status_code=401)
            if url.endswith("/rr_status"):
                return FakeResponse(text='{"status":"I"}')
            return FakeResponse(text=json.dumps({"result": model}))
        client = DuetClient("local", session=FakeSession(handler))
        self.assertEqual(client.connect(), 3)
        self.assertEqual(client.get_position(), {"U": 1.25})
        self.assertEqual(client.get_homed_axes(), {"U"})

    def test_sbc_model_read_sends_session_key(self):
        def handler(method, url, kwargs):
            if url.endswith("/machine/connect"):
                return FakeResponse(text='{"sessionKey":"abc"}')
            if url.endswith("/machine/model"):
                self.assertEqual(kwargs["headers"]["X-Session-Key"], "abc")
                return FakeResponse(text='{"boards":[{"firmwareVersion":"3.6.0"}]}')
            return FakeResponse(status_code=404)
        client = DuetClient("local", session=FakeSession(handler))
        self.assertEqual(client.connect(), 3)

    def test_03_standalone_rrf3_detected_homed_from_model(self):
        model = {
            "firmwareName": "RepRapFirmware",
            "firmwareVersion": "3.4.5",
            "move": {"axes": [
                {"letter": "X", "homed": True, "userPosition": 1.5},
                {"letter": "Y", "homed": False, "userPosition": 0.0},
            ]},
        }

        def handler(method, url, kwargs):
            if url.endswith("/rr_status"):
                return FakeResponse(text='{"status":"I"}')
            if url.endswith("/rr_model"):
                return FakeResponse(text=json.dumps(model))
            return FakeResponse(status_code=404)

        client = DuetClient("127.0.0.1", session=FakeSession(handler))
        self.assertEqual(client.connect(), 3)
        self.assertEqual(client.protocol, "rrf")
        self.assertEqual(client.get_homed_axes(), {"X"})
        self.assertEqual(client.get_position(), {"X": 1.5, "Y": 0.0})

    def test_04_dropped_ack_does_not_repeat_motion(self):
        def handler(method, url, kwargs):
            if url.endswith("/rr_status"):
                return FakeResponse(text='{"status":"I"}')
            if url.endswith("/rr_gcode"):
                raise requests.ConnectionError("connection reset")
            if url.endswith("/rr_reply"):
                return FakeResponse(text='{"reply":""}')
            return FakeResponse()

        session = FakeSession(handler)
        client = DuetClient("127.0.0.1", session=session)
        client.protocol = "rrf"
        with self.assertRaises(DuetError):
            client.send_gcode("G1 X0.5 F100")
        self.assertTrue(client.motion_unconfirmed)
        gcode_calls = [u for (m, u, k) in session.requests if u.endswith("/rr_gcode")]
        self.assertEqual(len(gcode_calls), 1)

    def test_11_sbc_code_text_plain(self):
        def handler(method, url, kwargs):
            if "/rr_" in url:
                return FakeResponse(status_code=404)
            if url.endswith("/machine/connect"):
                return FakeResponse(text='{"sessionKey":"abc"}')
            if url.endswith("/machine/status"):
                return FakeResponse(text='{}')
            if url.endswith("/machine/model"):
                return FakeResponse(text=json.dumps({"firmwareName": "RepRapFirmware", "firmwareVersion": "3.4.5"}))
            if url.endswith("/machine/code"):
                return FakeResponse()
            return FakeResponse(status_code=404)

        session = FakeSession(handler)
        client = DuetClient("127.0.0.1", session=session)
        client.connect()
        self.assertEqual(client.protocol, "sbc")
        client.send_gcode("G1 X0.5 F100")
        code_calls = [(m, u, k) for (m, u, k) in session.requests if u.endswith("/machine/code")]
        self.assertEqual(len(code_calls), 1)
        m, u, k = code_calls[0]
        self.assertEqual(m, "POST")
        self.assertEqual(k.get("data"), "G1 X0.5 F100")
        self.assertEqual(k.get("headers", {}).get("Content-Type"), "text/plain")

    def test_12_sbc_session_key_header(self):
        def handler(method, url, kwargs):
            if "/rr_" in url:
                return FakeResponse(status_code=404)
            if url.endswith("/machine/connect"):
                return FakeResponse(text='{"sessionKey":"secret-123"}')
            if url.endswith("/machine/status"):
                return FakeResponse(text='{}')
            if url.endswith("/machine/model"):
                return FakeResponse(text=json.dumps({"firmwareName": "RepRapFirmware", "firmwareVersion": "3.4.5"}))
            if url.endswith("/machine/code"):
                return FakeResponse()
            return FakeResponse(status_code=404)

        session = FakeSession(handler)
        client = DuetClient("127.0.0.1", session=session)
        client.connect()
        self.assertEqual(client.protocol, "sbc")
        client.send_gcode("M114")
        code_calls = [(m, u, k) for (m, u, k) in session.requests if u.endswith("/machine/code")]
        self.assertEqual(code_calls[0][2].get("headers", {}).get("X-Session-Key"), "secret-123")

    def test_13_position_from_machine_model(self):
        model = {"move": {"axes": [{"letter": "X", "userPosition": 12.0}]}}

        def handler(method, url, kwargs):
            if "/rr_" in url:
                return FakeResponse(status_code=404)
            if url.endswith("/machine/connect"):
                return FakeResponse(text='{"sessionKey":"abc"}')
            if url.endswith("/machine/status"):
                return FakeResponse(text='{}')
            if url.endswith("/machine/model"):
                return FakeResponse(text=json.dumps(model))
            return FakeResponse(status_code=404)

        client = DuetClient("127.0.0.1", session=FakeSession(handler))
        client.connect()
        self.assertEqual(client.protocol, "sbc")
        self.assertEqual(client.get_position(), {"X": 12.0})

    def test_14_delayed_empty_m114_is_error(self):
        def handler(method, url, kwargs):
            if url.endswith("/rr_status"):
                return FakeResponse(text='{"status":"I"}')
            if url.endswith("/rr_model"):
                return FakeResponse(text='{}')
            if url.endswith("/rr_gcode"):
                return FakeResponse(text='{"buff":0}')
            if url.endswith("/rr_reply"):
                return FakeResponse(text='{"reply":""}')
            return FakeResponse()

        client = DuetClient("127.0.0.1", session=FakeSession(handler))
        client.protocol = "rrf"
        with self.assertRaises(DuetError):
            client.get_position()

    def test_17_parser_handles_list(self):
        self.assertEqual(DuetClient._extract_axes([]), [])
        self.assertEqual(DuetClient._extract_axes(["a", "b"]), [])
        self.assertEqual(DuetClient._position_from_model([]), {})
        self.assertEqual(DuetClient._position_from_model({"axes": ["x"]}), {})

    def test_m114_parser_ignores_count_section(self):
        reply = "X:1.000 Y:2.000 Z:3.000 Count X:80 Y:160 Z:240"
        self.assertEqual(
            DuetClient._parse_m114(reply),
            {"X": 1.0, "Y": 2.0, "Z": 3.0},
        )

    def test_blocker1_no_mutating_retry_after_401(self):
        def handler(method, url, kwargs):
            if url.endswith("/rr_status"):
                return FakeResponse(text='{"status":"I"}')
            if url.endswith("/rr_model"):
                return FakeResponse(text='{"firmwareName":"RepRapFirmware","firmwareVersion":"3.4.5"}')
            if url.endswith("/rr_gcode"):
                return FakeResponse(status_code=401)
            if url.endswith("/rr_reply"):
                return FakeResponse(text='{"reply":""}')
            return FakeResponse()

        session = FakeSession(handler)
        client = DuetClient("127.0.0.1", session=session)
        client.connect()
        with self.assertRaises(DuetError):
            client.send_gcode("G1 X0.5 F100")
        self.assertTrue(client.motion_unconfirmed)
        gcode_calls = [u for (m, u, k) in session.requests if u.endswith("/rr_gcode")]
        self.assertEqual(len(gcode_calls), 1)

    def test_blocker3_reply_bound_to_current_command(self):
        replies = ["Error: old stale reply", "X:12.000"]

        def handler(method, url, kwargs):
            if url.endswith("/rr_status"):
                return FakeResponse(text='{"status":"I"}')
            if url.endswith("/rr_model"):
                return FakeResponse(text='{}')
            if url.endswith("/rr_reply"):
                r = replies.pop(0) if replies else ""
                return FakeResponse(text=json.dumps({"reply": r}))
            if url.endswith("/rr_gcode"):
                return FakeResponse(text='{"buff":0}')
            return FakeResponse()

        client = DuetClient("127.0.0.1", session=FakeSession(handler))
        client.protocol = "rrf"
        # старый ошибочный reply должен быть осушён и не перепутан с ответом M114
        self.assertEqual(client.get_position(), {"X": 12.0})

    def test_sbc_code_error_response_marks_unconfirmed(self):
        def handler(method, url, kwargs):
            if "/rr_" in url:
                return FakeResponse(status_code=404)
            if url.endswith("/machine/connect"):
                return FakeResponse(text='{"sessionKey":"abc"}')
            if url.endswith("/machine/status"):
                return FakeResponse(text='{}')
            if url.endswith("/machine/model"):
                return FakeResponse(text=json.dumps({"firmwareName": "RepRapFirmware", "firmwareVersion": "3.4.5"}))
            if url.endswith("/machine/code"):
                return FakeResponse(text="Error: some command failure")
            return FakeResponse(status_code=404)

        session = FakeSession(handler)
        client = DuetClient("127.0.0.1", session=session)
        client.connect()
        with self.assertRaises(DuetError):
            client.send_gcode("G1 X0.5 F100")
        self.assertTrue(client.motion_unconfirmed)
        code_calls = [u for (m, u, k) in session.requests if u.endswith("/machine/code")]
        self.assertEqual(len(code_calls), 1)


class ValidationTests(BaseAppTest):
    def test_config_available(self):
        data = self.client.get("/api/config").get_json()
        self.assertIn("axes", data)
        self.assertTrue(data["board"]["mock"])

    def test_config_rejects_bad_input(self):
        with self.assertRaises(app_module.ValidationError):
            app_module.validate_config({"board": {}, "axes": [{"letter": "X"}, {"letter": "x"}]})
        with self.assertRaises(app_module.ValidationError):
            app_module.validate_config({"board": {"ip": "not a valid ip!!"}, "axes": []})
        with self.assertRaises(app_module.ValidationError):
            app_module.validate_config({"board": {}, "axes": [{"letter": "XX"}]})

    def test_bool_flag_strict(self):
        with self.assertRaises(app_module.ValidationError):
            app_module._ensure_bool("false", "x")
        with self.assertRaises(app_module.ValidationError):
            app_module._ensure_bool("0", "x")
        self.assertIs(app_module._ensure_bool(True, "x"), True)
        self.assertIs(app_module._ensure_bool(False, "x"), False)

    def test_non_json_body_returns_415(self):
        r = self.client.post("/api/move", data="not json", content_type="text/plain")
        self.assertEqual(r.status_code, 415)

    def test_json_list_body_rejected(self):
        r = self.client.post("/api/move", json=["a", "b"])
        self.assertEqual(r.status_code, 400)

    def test_cross_origin_mutation_rejected(self):
        r = self.client.post("/api/move", json=_move_body(step=0.1), headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_raw_gcode_disabled_by_default(self):
        r = self.client.post("/api/gcode", json={"code": "M18"})
        self.assertEqual(r.status_code, 403)

    def test_macro_requires_confirmation(self):
        self._set_reference("X", "Y")
        self.client.post("/api/macros", json=[{"name": "home", "position": {"X": 1.0, "Y": 2.0}}])
        self.assertEqual(self.client.post("/api/macros/run", json={"name": "home"}).status_code, 409)
        self.assertEqual(self.client.post("/api/macros/run", json={"name": "home", "confirm": True}).status_code, 200)

    def test_bad_macro_rejected(self):
        r = self.client.post("/api/macros", json=[{"name": "bad", "position": {"W": 1.0}}])
        self.assertEqual(r.status_code, 400)

    def test_macros_position_limits(self):
        config = app_module.validate_config({
            "board": {"ip": "127.0.0.1", "mock": True},
            "axes": [{"letter": "X", "name": "X", "min_position": 0, "max_position": 10}],
            "defaults": {},
        })
        macros = app_module.validate_macros([{"name": "ok", "position": {"X": 5.0}}], config)
        self.assertEqual(macros[0]["position"]["X"], 5.0)
        with self.assertRaises(app_module.ValidationError):
            app_module.validate_macros([{"name": "bad", "position": {"X": 20.0}}], config)

    def test_lead_screw_kinematics_formula_and_defaults(self):
        cfg = app_module.validate_config({
            "board": {"ip": "127.0.0.1", "mock": True},
            "axes": [
                {"letter": "X", "name": "X"},
                {"letter": "Y", "name": "Y", "screw_lead_mm": 1.0, "steps_per_mm": 1600.0},
                {"letter": "Z", "name": "Z", "screw_lead_mm": 6.0},
            ],
            "defaults": {},
        })
        ax_x, ax_y, ax_z = cfg["axes"]
        # 28H30H0604A2: 1.8°, 16x, винт 2.0 мм/об -> 1600 шагов/мм, 600 мА
        self.assertEqual(ax_x["step_angle_deg"], 1.8)
        self.assertEqual(ax_x["microstepping"], 16)
        self.assertEqual(ax_x["screw_lead_mm"], 2.0)
        self.assertEqual(ax_x["steps_per_mm"], 1600.0)
        self.assertEqual(ax_x["current_mA"], 600.0)
        # Изменение screw_lead_mm=1.0 обязано пересчитать старое steps_per_mm -> 3200.0
        self.assertEqual(ax_y["steps_per_mm"], 3200.0)
        # Дробный M92 для винта 6 мм/об: 3200 / 6 = 533.3333
        self.assertAlmostEqual(ax_z["steps_per_mm"], 533.3333, places=4)
        # Некорректный делитель микрошага отклоняется
        with self.assertRaises(app_module.ValidationError):
            app_module.validate_config({
                "board": {"ip": "127.0.0.1", "mock": True},
                "axes": [{"letter": "X", "microstepping": 10}],
            })

    def test_connect_applies_m350_before_m92_and_motor_params(self):
        cfg = app_module.validate_config({
            "board": {"ip": "127.0.0.1", "mock": True},
            "axes": [
                {"letter": "X", "screw_lead_mm": 2.0, "current_mA": 600},
                {"letter": "Y", "screw_lead_mm": 1.0, "current_mA": 600},
            ],
        })
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        r = self.client.post("/api/connect", json={"ip": "127.0.0.1", "mock": True, "password": ""})
        self.assertEqual(r.status_code, 200)
        mock = app_module.get_client()
        m350_idx = next(i for i, cmd in enumerate(mock.log) if cmd.startswith("M350"))
        m92_idx = next(i for i, cmd in enumerate(mock.log) if cmd.startswith("M92"))
        self.assertLess(m350_idx, m92_idx)
        self.assertIn("G21", mock.log)
        self.assertEqual(mock.steps_per_mm["X"], 1600.0)
        self.assertEqual(mock.steps_per_mm["Y"], 3200.0)
        self.assertEqual(mock.currents["X"], 600)
        self.assertEqual(mock.accelerations["X"], 25.0)
        self.assertEqual(mock.jerks["X"], 12.0)

    def test_non_16x_microstepping_uses_i0_and_preserves_m92(self):
        cfg = app_module.validate_config({
            "board": {"ip": "127.0.0.1", "mock": True},
            "axes": [
                {"letter": "X", "microstepping": 32, "screw_lead_mm": 2.0},
                {"letter": "Y", "microstepping": 16, "screw_lead_mm": 2.0},
            ],
        })
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        r = self.client.post("/api/connect", json={"ip": "127.0.0.1", "mock": True, "password": ""})
        self.assertEqual(r.status_code, 200)
        mock = app_module.get_client()
        self.assertIn("M350 Y16 I1", mock.log)
        self.assertIn("M350 X32 I0", mock.log)
        self.assertEqual(mock.steps_per_mm["X"], 3200.0)
        self.assertEqual(mock.steps_per_mm["Y"], 1600.0)

    def test_settings_apply_updates_screw_lead_and_microstepping(self):
        self.client.post("/api/connect", json={"ip": "127.0.0.1", "mock": True, "password": ""})
        mock = app_module.get_client()
        r = self.client.post("/api/settings/apply", json={
            "microsteps": {"X": 32},
            "screw_leads": {"Y": 1.0},
        })
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        # X: 32x при винте 2.0 мм/об -> 3200 шагов/мм; Y: 16x при винте 1.0 мм/об -> 3200 шагов/мм
        self.assertEqual(mock.microstepping["X"], 32)
        self.assertEqual(mock.steps_per_mm["X"], 3200.0)
        self.assertEqual(mock.steps_per_mm["Y"], 3200.0)

    def test_recover_reapplies_kinematics_after_board_restart(self):
        cfg = self.make_config(axes=[self._axis("X", has_endstop=False, screw_lead_mm=2.0)])
        app_module.save_json(config_store.CONFIG_PATH, cfg)
        app_module.reset_client()
        self.client.post("/api/connect", json={"ip": "127.0.0.1", "mock": True, "password": ""})
        mock = app_module.get_client()
        self.assertEqual(mock.steps_per_mm["X"], 1600.0)
        # Плата перезагрузилась и сбросила M92 к дефолтным 80 шагов/мм
        mock.restart()
        mock.motion_unconfirmed = True
        self.assertEqual(mock.steps_per_mm["X"], 80.0)
        r = self.client.post("/api/recover", json={"confirm": True})
        self.assertEqual(r.status_code, 200)
        self._set_reference("X")
        self.assertEqual(mock.steps_per_mm["X"], 1600.0)

    def test_m92_and_m350_are_mutating_never_retried(self):
        for code in ("M92 X1600", "M350 X16 I1", "M201 X25", "M566 X12", "G21"):
            def handler(method, url, kwargs):
                if url.endswith("/rr_status"):
                    return FakeResponse(text='{"status":"I"}')
                if url.endswith("/rr_gcode"):
                    raise requests.ConnectionError("dropped")
                if url.endswith("/rr_reply"):
                    return FakeResponse(text='{"reply":""}')
                return FakeResponse()

            session = FakeSession(handler)
            client = DuetClient("127.0.0.1", session=session)
            client.protocol = "rrf"
            with self.assertRaises(DuetError):
                client.send_gcode(code)
            self.assertTrue(client.motion_unconfirmed)
            gcode_calls = [u for (m, u, k) in session.requests if u.endswith("/rr_gcode")]
            self.assertEqual(len(gcode_calls), 1)

    def test_saved_boards_crud_and_password_sanitization(self):
        r = self.client.post("/api/boards", json={
            "name": "Плата 2",
            "ip": "192.168.1.105",
            "password": "secret-password",
            "mock": False,
        })
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        board = body["board"]
        self.assertEqual(board["name"], "Плата 2")
        self.assertEqual(board["ip"], "192.168.1.105")
        self.assertTrue(board["has_password"])
        self.assertNotIn("password", board)

        # GET /api/boards и GET /api/config не раскрывают пароль
        listed = self.client.get("/api/boards").get_json()["boards"]
        self.assertEqual(len(listed), 1)
        self.assertNotIn("password", listed[0])
        cfg_resp = self.client.get("/api/config").get_json()
        self.assertNotIn("password", cfg_resp["saved_boards"][0])

        # Валидация отклоняет некорректный IP
        bad = self.client.post("/api/boards", json={"name": "Bad", "ip": "not an ip!!"})
        self.assertEqual(bad.status_code, 400)

        # Удаление платы
        del_r = self.client.delete(f"/api/boards/{board['id']}")
        self.assertEqual(del_r.status_code, 200)
        self.assertEqual(del_r.get_json()["boards"], [])

    def test_multi_board_sessions_isolated(self):
        # Подключаем основную плату и вторую вкладку board-2
        r1 = self.client.post("/api/connect", json={"ip": "127.0.0.1", "mock": True, "password": ""})
        self.assertEqual(r1.status_code, 200)
        r2 = self.client.post(
            "/api/connect",
            json={"ip": "192.168.1.202", "mock": True, "password": ""},
            headers={"X-Board-Id": "board-2"},
        )
        self.assertEqual(r2.status_code, 200)

        # На board-2 задаём ноль и двигаем X на +0.5; на default ноль ещё даже не задан
        r_ref = self.client.post(
            "/api/set_position",
            json={"confirm": True, "axes": ["X"]},
            headers={"X-Board-Id": "board-2"},
        )
        self.assertEqual(r_ref.status_code, 200)
        r_move2 = self.client.post("/api/move", json=_move_body(step=0.5), headers={"X-Board-Id": "board-2"})
        self.assertEqual(r_move2.status_code, 200)

        # default по-прежнему требует ручного нуля и остаётся в 0.0
        r_move1 = self.client.post("/api/move", json=_move_body(step=0.1))
        self.assertEqual(r_move1.status_code, 400)
        pos1 = self.client.get("/api/position").get_json()["position"]
        pos2 = self.client.get("/api/position", headers={"X-Board-Id": "board-2"}).get_json()["position"]
        self.assertAlmostEqual(pos1["X"], 0.0, places=6)
        self.assertAlmostEqual(pos2["X"], 0.5, places=6)

        # Сохранённые позиции (макросы) изолированы по board_id
        self.client.post(
            "/api/macros",
            json=[{"name": "B2Pos", "position": {"X": 0.5}}],
            headers={"X-Board-Id": "board-2"},
        )
        self.assertEqual(self.client.get("/api/macros").get_json(), [])
        self.assertEqual(len(self.client.get("/api/macros", headers={"X-Board-Id": "board-2"}).get_json()), 1)

    def test_connect_using_saved_board_id_and_non_default_does_not_overwrite_config(self):
        before_cfg = self.client.get("/api/config").get_json()
        saved = self.client.post("/api/boards", json={
            "name": "Стенд B",
            "ip": "192.168.1.250",
            "password": "pw-b",
            "mock": True,
        }).get_json()["board"]

        r = self.client.post(
            "/api/connect",
            json={"ip": "192.168.1.250", "mock": True, "password": "", "saved_board_id": saved["id"]},
            headers={"X-Board-Id": "board-2"},
        )
        self.assertEqual(r.status_code, 200)
        after_cfg = self.client.get("/api/config").get_json()
        self.assertEqual(after_cfg["board"]["ip"], before_cfg["board"]["ip"])

    def test_delete_session_cleanup(self):
        self.client.post(
            "/api/connect",
            json={"ip": "192.168.1.202", "mock": True, "password": ""},
            headers={"X-Board-Id": "board-2"},
        )
        self.assertIn("board-2", motion._sessions)
        r = self.client.delete("/api/sessions/board-2")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("board-2", motion._sessions)
        self.assertEqual(self.client.delete("/api/sessions/default").status_code, 400)

    def test_unconnected_tab_never_falls_back_to_default_board(self):
        r_pos = self.client.get("/api/position", headers={"X-Board-Id": "board-9"})
        self.assertEqual(r_pos.status_code, 502)
        self.assertIsNone(motion.get_session("board-9").client)

        r_move = self.client.post("/api/move", json=_move_body(step=0.1), headers={"X-Board-Id": "board-9"})
        self.assertNotEqual(r_move.status_code, 200)
        self.assertIsNone(motion.get_session("board-9").client)

    def test_config_save_resets_other_tab_sessions(self):
        r_conn = self.client.post(
            "/api/connect",
            json={"ip": "192.168.1.202", "mock": True, "password": ""},
            headers={"X-Board-Id": "board-2"},
        )
        self.assertEqual(r_conn.status_code, 200)
        self.assertIsNotNone(motion.get_session("board-2").client)

        cfg = self.client.get("/api/config").get_json()
        r_save = self.client.post("/api/config", json=cfg)
        self.assertEqual(r_save.status_code, 200)
        self.assertIsNone(motion.get_session("board-2").client)

    def test_browser_shortcut_assets_served(self):
        for url in (
            "/favicon.ico",
            "/static/icon.svg",
            "/static/icon-192.png",
            "/static/icon-512.png",
            "/static/manifest.json",
        ):
            with self.client.get(url) as r:
                self.assertEqual(r.status_code, 200, f"{url} returned {r.status_code}")
        with self.client.get("/static/manifest.json") as r:
            manifest = r.get_json()
        self.assertEqual(manifest["start_url"], "/")
        types = {icon["type"] for icon in manifest["icons"]}
        self.assertIn("image/png", types)
        self.assertIn("image/svg+xml", types)


if __name__ == "__main__":
    unittest.main()
