"""Имитация платы Duet для отладки и тестов."""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set

from duet_errors import DuetError

PROTOCOL_RRF = "rrf"


def _fmt_gcode_num(value: float) -> str:
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text if text and text != "-0" else "0"


class MockDuetClient:
    """Имитация платы для отладки без железа и для регрессионных тестов."""

    def __init__(self, *args, **kwargs):
        self.major = 3
        self.protocol = PROTOCOL_RRF
        self.relative = False
        self.units_mm: bool = True
        self.position: Dict[str, float] = {"X": 0.0, "Y": 0.0, "Z": 0.0}
        self.homed: Set[str] = set()  # реалистично: после включения ничего не homed
        self.motors_enabled: bool = True
        # Заводские значения RepRapFirmware (ременные X/Y=80, Z=400) до настройки под винт:
        self.microstepping: Dict[str, int] = {"X": 16, "Y": 16, "Z": 16}
        self.steps_per_mm: Dict[str, float] = {"X": 80.0, "Y": 80.0, "Z": 400.0}
        self.currents: Dict[str, int] = {"X": 800, "Y": 800, "Z": 800}
        self.speeds: Dict[str, float] = {"X": 6000.0, "Y": 6000.0, "Z": 300.0}
        self.accelerations: Dict[str, float] = {"X": 500.0, "Y": 500.0, "Z": 20.0}
        self.jerks: Dict[str, float] = {"X": 500.0, "Y": 500.0, "Z": 12.0}
        self.kinematics_applied: bool = False
        self.limits: Dict[str, tuple] = {}
        self.log: List[str] = []
        self.motion_unconfirmed: bool = False
        self.inconsistent: bool = False
        self.homed_unknown: bool = False
        self.firmware_error: Optional[str] = None
        self._home_position: Dict[str, float] = dict(self.position)

    def connect(self) -> int:
        return self.major

    def set_limits(self, limits: Dict[str, tuple]) -> None:
        self.limits = dict(limits)

    def restart(self) -> None:
        """Имитация перезапуска платы: логическая опора (homed) и RAM-настройки теряются."""
        self.homed = set()
        self.motors_enabled = True
        self.microstepping = {"X": 16, "Y": 16, "Z": 16}
        self.steps_per_mm = {"X": 80.0, "Y": 80.0, "Z": 400.0}
        self.kinematics_applied = False
        self.log.append(";restart")

    def send_gcode(self, code: str) -> None:
        line = code.strip()
        if not line:
            return
        self.log.append(line)
        if line == "G91":
            self.relative = True
        elif line == "G90":
            self.relative = False
        elif line == "G21":
            self.units_mm = True
        elif line == "G20":
            self.units_mm = False
        elif line.startswith("G28"):
            self._apply_home(line)
        elif line.startswith("G92"):
            self._apply_g92(line)
        elif line.startswith("G1"):
            self._apply_move(line)
        elif line.startswith("M350"):
            self._apply_m350(line)
        elif line.startswith("M92"):
            for match in re.finditer(r"([A-Z])(\d+(?:\.\d+)?)", line[3:]):
                self.steps_per_mm[match.group(1)] = float(match.group(2))
        elif line.startswith("M906"):
            for match in re.finditer(r"([A-HJ-Z])(\d+(?:\.\d+)?)", line[4:]):
                self.currents[match.group(1)] = int(float(match.group(2)))
        elif line.startswith("M203"):
            for match in re.finditer(r"([A-Z])(\d+(?:\.\d+)?)", line[4:]):
                self.speeds[match.group(1)] = float(match.group(2))
        elif line.startswith("M201"):
            for match in re.finditer(r"([A-Z])(\d+(?:\.\d+)?)", line[4:]):
                self.accelerations[match.group(1)] = float(match.group(2))
        elif line.startswith("M566"):
            for match in re.finditer(r"([A-Z])(\d+(?:\.\d+)?)", line[4:]):
                self.jerks[match.group(1)] = float(match.group(2))
        elif line.startswith(("M114", "M17", "M18")):
            if line.startswith("M17"):
                self.motors_enabled = True
            elif line.startswith("M18"):
                self.motors_enabled = False
        else:
            raise DuetError(f"Error: unknown command {line}")

    def _apply_m350(self, line: str) -> None:
        """Имитирует M350 на Duet 2 WiFi (TMC2660): I1 только при 16x, смена микрошага масштабирует M92."""
        body = line[4:]
        interp_match = re.search(r"\bI(\d+)\b", body)
        interp = int(interp_match.group(1)) if interp_match else 0
        updates = [(m.group(1), int(m.group(2))) for m in re.finditer(r"\b([A-HJ-Z])(\d+)\b", body)]
        if interp == 1 and any(val != 16 for _, val in updates):
            raise DuetError("Error: Interpolation is only supported at 16x microstepping")
        for axis, new_ms in updates:
            old_ms = self.microstepping.get(axis, 16)
            if old_ms > 0 and axis in self.steps_per_mm:
                self.steps_per_mm[axis] = self.steps_per_mm[axis] * (new_ms / old_ms)
            self.microstepping[axis] = new_ms

    def send_gcodes(self, codes: Iterable[str]) -> None:
        for code in codes:
            self.send_gcode(code)

    def _apply_move(self, line: str) -> None:
        for match in re.finditer(r"([A-Z])(-?\d+(?:\.\d+)?)", line):
            axis, val = match.group(1), float(match.group(2))
            if axis not in self.position:
                continue
            if not self.motors_enabled:
                raise DuetError(f"Error: Motors off for axis {axis}")
            if self.firmware_error:
                err = self.firmware_error
                self.firmware_error = None
                raise DuetError(err)
            target = (self.position.get(axis, 0.0) + val) if self.relative else val
            lo, hi = self.limits.get(axis, (None, None))
            if lo is not None and target < lo - 1e-9:
                raise DuetError(f"Error: Target position below minimum for axis {axis}")
            if hi is not None and target > hi + 1e-9:
                raise DuetError(f"Error: Target position above maximum for axis {axis}")
            self.position[axis] = target

    def _apply_home(self, line: str) -> None:
        axes = re.findall(r"[XYZUVWABC]", line)
        targets = [a for a in axes if a in self.position] if axes else list(self.position.keys())
        for axis in targets:
            self.position[axis] = self._home_position.get(axis, 0.0)
            self.homed.add(axis)

    def _apply_g92(self, line: str) -> None:
        """G92 задаёт текущую позицию без движения и БЕЗ установки homed-флага."""
        for match in re.finditer(r"([A-Z])(-?\d+(?:\.\d+)?)", line):
            axis, val = match.group(1), float(match.group(2))
            if axis in self.position:
                self.position[axis] = val

    def get_position(self) -> Dict[str, float]:
        return dict(self.position)

    def get_homed_axes(self) -> Optional[Set[str]]:
        if self.homed_unknown:
            return None
        return set(self.homed)

    def resync(self) -> None:
        """Читает состояние (НЕ снимает флаги неподтверждённости)."""
        # У mock состояние уже локальное; явно ничего не сбрасываем.

    def recover(self) -> None:
        """Явное восстановление: G90 + проверка позиции, затем снятие флагов."""
        self.send_gcode("G90")
        self.get_position()
        self.motion_unconfirmed = False
        self.inconsistent = False

    def set_units_mm(self) -> None:
        self.send_gcode("G21")

    def set_microstepping(self, microsteps: Dict[str, int]) -> None:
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
        self.send_gcode("M906 " + " ".join(f"{k}{int(v)}" for k, v in currents.items()))

    def set_speeds(self, speeds: Dict[str, float]) -> None:
        self.send_gcode("M203 " + " ".join(f"{k}{int(v)}" for k, v in speeds.items()))

    def set_accelerations(self, accelerations: Dict[str, float]) -> None:
        parts = " ".join(f"{k}{_fmt_gcode_num(v)}" for k, v in accelerations.items())
        if parts:
            self.send_gcode(f"M201 {parts}")

    def set_jerks(self, jerks: Dict[str, float]) -> None:
        parts = " ".join(f"{k}{_fmt_gcode_num(v)}" for k, v in jerks.items())
        if parts:
            self.send_gcode(f"M566 {parts}")

    def apply_axis_config(self, axes: Iterable[Dict[str, Any]]) -> None:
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
