"""The ink-marker production line: state machine, material flow and faults.

The line has five stations in a row. Every cycle the marker at the last
station leaves as a good part, every other marker moves one station on, a new
body is fed into station 1, and each station works on the marker it holds.
A station that finds a defect ejects the marker into the reject bin straight
away and records why.

State machine (Start, Stop and Reset are the HMI buttons):

    IDLE --Start--> RUNNING --Stop--> STOPPED --Start--> RUNNING
    any  --fault or E-stop--> FAULTED --Reset (if safe)--> IDLE
    IDLE/STOPPED --Reset--> IDLE with counters cleared (new batch)
"""
import random
import threading
import time
from collections import deque
from typing import Callable, Deque, List, Optional

from . import config as C
from .cmms import Maintenance
from .models import STATE_CODES, Defect, Event, Fault, MachineState, Marker
from .quality import QualityControl
from .stations import STATION_FUNCTIONS, StationContext

FAULT_TEXT = {
    "JAM": "Tip press jammed at S3: marker stuck in the press nest",
    "OVERTEMP": "Motor over-temperature: {temp:.1f} °C is above the {trip:.0f} °C trip limit",
    "INK_EMPTY": "Ink tank empty: {level:.1f} % left, filling stopped",
    "ESTOP": "Emergency stop pressed",
}
FAULT_STATION = {"JAM": "S3", "OVERTEMP": "LINE", "INK_EMPTY": "S2", "ESTOP": "LINE"}


class ProductionLine:
    def __init__(self, seed: Optional[int] = None, clock: Callable[[], float] = time.time):
        self.rng = random.Random(seed)
        self.clock = clock
        self.lock = threading.RLock()
        self.sinks: List = []                  # storage back-ends (InfluxDB, memory)
        self.quality = QualityControl()
        self.cmms = Maintenance()
        self.state = MachineState.IDLE
        self.cycle_time = C.DEFAULT_CYCLE_TIME_S
        self.motor_temp = C.AMBIENT_TEMP + 4.0
        self.ink_temp = C.INK_TEMP_NOMINAL
        self.ink_level_pct = 100.0
        self.fan_failed = False                # injected disturbance
        self.heater_failed = False             # injected disturbance
        self.active_fault: Optional[Fault] = None
        self.faults: Deque[Fault] = deque(maxlen=100)
        self.events: Deque[Event] = deque(maxlen=200)
        self.finished: Deque[float] = deque(maxlen=2000)   # finish times for the rate
        self.slots: List[Optional[Marker]] = [None] * len(C.STATIONS)
        self.last_result: List[Optional[dict]] = [None] * len(C.STATIONS)
        self.serial_no = 0
        self.cycles = 0
        self._acc = 0.0
        self._last_publish = 0.0
        self._log("INFO", "Line powered on, state IDLE")

    # ------------------------------------------------------------------ #
    # Operator commands (HMI buttons)
    # ------------------------------------------------------------------ #
    def start(self) -> dict:
        with self.lock:
            if self.state == MachineState.FAULTED:
                return self._reply(False, "Cannot start: clear the fault with Reset first")
            if self.state == MachineState.RUNNING:
                return self._reply(False, "Line is already running")
            if self.ink_level_pct <= C.INK_TANK_EMPTY_PCT:
                return self._reply(False, "Cannot start: ink tank is empty, refill it first")
            self._set_state(MachineState.RUNNING, "Start pressed")
            return self._reply(True, "Line started")

    def stop(self) -> dict:
        with self.lock:
            if self.state != MachineState.RUNNING:
                return self._reply(False, "Line is not running")
            self._set_state(MachineState.STOPPED, "Stop pressed")
            return self._reply(True, "Line stopped, parts held in the stations")

    def reset(self) -> dict:
        with self.lock:
            now = self.clock()
            if self.state == MachineState.RUNNING:
                return self._reply(False, "Stop the line before Reset")
            if self.state == MachineState.FAULTED and self.active_fault:
                code = self.active_fault.code
                if code == "OVERTEMP" and self.motor_temp > C.MOTOR_TEMP_RESET_MAX:
                    return self._reply(False, f"Motor still {self.motor_temp:.1f} °C: "
                                              f"wait until it is below {C.MOTOR_TEMP_RESET_MAX:.0f} °C")
                if code == "INK_EMPTY" and self.ink_level_pct <= C.INK_TANK_EMPTY_PCT:
                    return self._reply(False, "Refill the ink tank before Reset")
                if code == "JAM" and self.slots[2] is not None:
                    jammed = self.slots[2]
                    self._reject(jammed, [Defect(
                        jammed.serial, "S3", "JAM_SCRAP",
                        "Scrapped: removed from the tip press while clearing the jam",
                        None, "no jam", now)])
                    self.slots[2] = None
                # the technician repairs any injected disturbance during the stop
                self.fan_failed = False
                self.heater_failed = False
                self.active_fault.cleared_at = now
                self.cmms.fault_cleared(self.active_fault.timestamp, now)
                self._publish_fault(self.active_fault, active=False)
                self._log("INFO", f"Fault {code} cleared by Reset")
                self.active_fault = None
                self._set_state(MachineState.IDLE, "Reset after fault")
                return self._reply(True, f"Fault {code} cleared, line ready")
            # Reset while IDLE or STOPPED: start a new batch
            self.heater_failed = False
            self.fan_failed = False
            self.slots = [None] * len(C.STATIONS)
            self.last_result = [None] * len(C.STATIONS)
            self.quality.reset()
            self.finished.clear()
            self._set_state(MachineState.IDLE, "Reset: counters cleared, new batch")
            return self._reply(True, "Counters cleared, new batch ready")

    def emergency_stop(self) -> dict:
        with self.lock:
            self._raise_fault("ESTOP")
            return self._reply(True, "Emergency stop")

    def refill_ink(self) -> dict:
        with self.lock:
            if self.state == MachineState.RUNNING:
                return self._reply(False, "Stop the line before refilling the ink tank")
            self.ink_level_pct = 100.0
            self._log("INFO", "Ink tank refilled to 100 %")
            self._publish_machine(force=True)
            return self._reply(True, "Ink tank refilled")

    def set_speed(self, cycle_time: float) -> dict:
        with self.lock:
            ct = max(C.MIN_CYCLE_TIME_S, min(C.MAX_CYCLE_TIME_S, float(cycle_time)))
            self.cycle_time = ct
            self._log("INFO", f"Cycle time set to {ct:.2f} s ({60 / ct:.0f} markers/min)")
            return self._reply(True, f"Cycle time {ct:.2f} s")

    def complete_work_order(self, wo_id: int) -> dict:
        with self.lock:
            wo = self.cmms.complete(wo_id, self.clock())
            if not wo:
                return self._reply(False, f"Work order {wo_id} not found or already done")
            self._log("INFO", f"Work order {wo.id} ({wo.kind.lower()}, {wo.station}) completed")
            return self._reply(True, f"Work order {wo.id} completed")

    def inject(self, kind: str) -> dict:
        """Simulate a disturbance so the fault handling can be demonstrated."""
        with self.lock:
            if kind == "jam":
                self._raise_fault("JAM")
            elif kind == "fan":
                self.fan_failed = True
                self._log("WARNING", "Cooling fan failure: motor temperature will rise")
            elif kind == "heater":
                self.heater_failed = True
                self._log("WARNING", "Ink heater thermostat stuck on: ink temperature rising")
            elif kind == "ink_low":
                self.ink_level_pct = min(self.ink_level_pct, 3.0)
                self._log("WARNING", "Ink tank nearly empty (simulated leak)")
            else:
                return self._reply(False, f"Unknown disturbance '{kind}'")
            return self._reply(True, f"Disturbance '{kind}' injected")

    # ------------------------------------------------------------------ #
    # Simulation
    # ------------------------------------------------------------------ #
    def tick(self, dt: float) -> None:
        """Advance the simulation by dt seconds of real time."""
        with self.lock:
            running = self.state == MachineState.RUNNING
            self._thermal(dt, running)
            if running:
                self.cmms.run_seconds += dt
                self._acc += dt
                while self._acc >= self.cycle_time and self.state == MachineState.RUNNING:
                    self._acc -= self.cycle_time
                    self.cycle()
            else:
                self._acc = 0.0
            self._publish_machine()

    def cycle(self) -> None:
        """One machine cycle: index the line by one station and process."""
        now = self.clock()
        self.cycles += 1
        # 1. the marker at the last station has passed every check: it is good
        last = self.slots[-1]
        if last is not None:
            last.status = "GOOD"
            self._finish(last)
        # 2. index the transfer: every marker moves one station on
        self.slots = [None] + self.slots[:-1]
        # 3. feed a new body into station 1
        self.serial_no += 1
        self.slots[0] = Marker(f"MK-{self.serial_no:06d}", now)
        # 4. every station works on the marker it holds
        for i, (sid, _name) in enumerate(C.STATIONS):
            marker = self.slots[i]
            if marker is None:
                continue
            wo = self.cmms.count_cycle(sid, now)
            if wo:
                self._log("WARNING", f"CMMS: work order {wo.id} raised, {sid} {wo.description.lower()}")
            ctx = StationContext(self.rng, now, self.ink_temp, self.cmms.wear_factor(sid))
            defects = STATION_FUNCTIONS[sid](marker, ctx)
            if sid == "S2":
                self.ink_level_pct -= 100.0 * marker.measurements["fill_volume"] / C.INK_TANK_CAPACITY_ML
            if defects:
                self._reject(marker, defects)
                self.slots[i] = None
                self.last_result[i] = {"serial": marker.serial, "ok": False,
                                       "code": defects[0].code, "reason": defects[0].reason}
            else:
                self.last_result[i] = {"serial": marker.serial, "ok": True, "code": "", "reason": ""}
        # 5. heat from the motor and presses, then the safety checks
        self.motor_temp += C.HEAT_PER_CYCLE * (3.0 if self.fan_failed else 1.0)
        self._check_limits()
        if self.state == MachineState.RUNNING and self.rng.random() < C.JAM_PROBABILITY:
            self._raise_fault("JAM")

    def _thermal(self, dt: float, running: bool) -> None:
        cooling = 0.0 if (self.fan_failed and running) else C.COOLING_RATE
        self.motor_temp -= cooling * (self.motor_temp - C.AMBIENT_TEMP) * dt
        set_point = 36.0 if self.heater_failed else C.INK_TEMP_NOMINAL
        self.ink_temp += 0.08 * (set_point - self.ink_temp) * dt + self.rng.gauss(0, 0.02)

    def _check_limits(self) -> None:
        if self.motor_temp >= C.MOTOR_TEMP_TRIP:
            self._raise_fault("OVERTEMP")
        elif self.ink_level_pct <= C.INK_TANK_EMPTY_PCT:
            self._raise_fault("INK_EMPTY")

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _finish(self, marker: Marker) -> None:
        self.quality.record(marker)
        self.finished.append(self.clock())
        for sink in self.sinks:
            sink.write_part(marker)

    def _reject(self, marker: Marker, defects: List[Defect]) -> None:
        marker.defects.extend(defects)
        marker.status = "DEFECTIVE"
        self._log("WARNING", f"{marker.serial} DEFECTIVE at {defects[0].station}: {defects[0].reason}")
        self._finish(marker)

    def _raise_fault(self, code: str) -> None:
        if self.active_fault is not None:
            return
        now = self.clock()
        msg = FAULT_TEXT[code].format(temp=self.motor_temp, trip=C.MOTOR_TEMP_TRIP,
                                      level=self.ink_level_pct)
        fault = Fault(code, msg, FAULT_STATION[code], now)
        self.active_fault = fault
        self.faults.appendleft(fault)
        wo = self.cmms.fault_raised(fault.station, msg, now)
        self._log("ALARM", f"FAULT {code}: {msg} (work order {wo.id})")
        self._publish_fault(fault, active=True)
        self._set_state(MachineState.FAULTED, f"Fault {code}")

    def _set_state(self, state: MachineState, why: str) -> None:
        if state != self.state:
            self._log("INFO", f"State {self.state.value} -> {state.value} ({why})")
        self.state = state
        self._publish_machine(force=True)

    def _log(self, level: str, message: str) -> None:
        self.events.appendleft(Event(self.clock(), level, message))

    def _reply(self, ok: bool, message: str) -> dict:
        if not ok:
            self._log("INFO", f"Command refused: {message}")
        return {"ok": ok, "message": message, "state": self.state.value}

    def rate_per_min(self) -> float:
        now = self.clock()
        return float(sum(1 for t in self.finished if now - t <= 60.0))

    def _publish_machine(self, force: bool = False) -> None:
        now = self.clock()
        if not force and now - self._last_publish < 1.0:
            return
        self._last_publish = now
        for sink in self.sinks:
            sink.write_machine(self)

    def _publish_fault(self, fault: Fault, active: bool) -> None:
        for sink in self.sinks:
            sink.write_fault(fault, active)

    # ------------------------------------------------------------------ #
    # Read-out for the HMI
    # ------------------------------------------------------------------ #
    def snapshot(self) -> dict:
        with self.lock:
            stations = []
            for i, (sid, name) in enumerate(C.STATIONS):
                m = self.slots[i]
                stations.append({
                    "id": sid, "name": name,
                    "serial": m.serial if m else None,
                    "measurements": {k: round(v, 2) for k, v in m.measurements.items()} if m else {},
                    "last": self.last_result[i],
                    "faulted": bool(self.active_fault and self.active_fault.station == sid),
                })
            warnings = []
            if self.motor_temp >= C.MOTOR_TEMP_WARN:
                warnings.append(f"Motor temperature high: {self.motor_temp:.1f} °C")
            lo, hi = C.INK_TEMP_RANGE
            if not lo <= self.ink_temp <= hi:
                warnings.append(f"Ink temperature out of range: {self.ink_temp:.1f} °C")
            if self.ink_level_pct <= C.INK_TANK_LOW_PCT:
                warnings.append(f"Ink tank low: {self.ink_level_pct:.1f} %")
            q = self.quality.summary()
            return {
                "time": self.clock(),
                "state": self.state.value,
                "state_code": STATE_CODES[self.state],
                "cycle_time": self.cycle_time,
                "rate_per_min": self.rate_per_min(),
                "motor_temp": round(self.motor_temp, 2),
                "ink_temp": round(self.ink_temp, 2),
                "ink_level_pct": round(self.ink_level_pct, 2),
                "limits": {"motor_warn": C.MOTOR_TEMP_WARN, "motor_trip": C.MOTOR_TEMP_TRIP,
                           "ink_low": C.INK_TANK_LOW_PCT, "ink_temp_range": list(C.INK_TEMP_RANGE)},
                "active_fault": self.active_fault.to_dict() if self.active_fault else None,
                "warnings": warnings,
                "stations": stations,
                "counters": {k: q[k] for k in ("produced", "good", "defective", "yield_pct")},
                "quality": q,
                "cmms": self.cmms.summary(),
                "events": [e.to_dict() for e in list(self.events)[:40]],
                "faults": [f.to_dict() for f in list(self.faults)[:20]],
            }


class LineRunner(threading.Thread):
    """Drives ProductionLine.tick() in real time in a background thread."""

    def __init__(self, line: ProductionLine, period: float = 0.1):
        super().__init__(daemon=True, name="line-runner")
        self.line = line
        self.period = period
        self._stop_evt = threading.Event()

    def run(self) -> None:
        last = time.monotonic()
        while not self._stop_evt.is_set():
            now = time.monotonic()
            self.line.tick(now - last)
            last = now
            self._stop_evt.wait(self.period)

    def shutdown(self) -> None:
        self._stop_evt.set()
