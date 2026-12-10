"""Tests for the state machine, defect detection, faults, QC and CMMS."""
import random

import pytest

from backend import config as C
from backend.line import ProductionLine
from backend.models import MachineState, Marker
from backend.stations import StationContext, s2_fill, s3_tip, s5_quality
from backend.storage import MemorySink


class FakeClock:
    def __init__(self):
        self.t = 1_000.0

    def __call__(self):
        return self.t


def make_line(seed=42):
    clock = FakeClock()
    line = ProductionLine(seed=seed, clock=clock)
    sink = MemorySink()
    line.sinks.append(sink)
    return line, clock, sink


def run(line, clock, seconds, dt=0.1):
    for _ in range(int(seconds / dt)):
        clock.t += dt
        line.tick(dt)


# ---- state machine ------------------------------------------------------
def test_start_stop_reset_cycle():
    line, clock, _ = make_line()
    assert line.state == MachineState.IDLE
    assert line.start()["ok"] and line.state == MachineState.RUNNING
    assert not line.start()["ok"]                       # already running
    assert not line.reset()["ok"]                       # must stop first
    assert line.stop()["ok"] and line.state == MachineState.STOPPED
    assert line.start()["ok"] and line.state == MachineState.RUNNING


def test_reset_when_stopped_clears_counters():
    line, clock, _ = make_line()
    line.start()
    run(line, clock, 20)
    line.stop()
    assert line.quality.produced > 0
    assert line.reset()["ok"]
    assert line.quality.produced == 0 and line.state == MachineState.IDLE


def test_parts_flow_through_five_stations():
    line, clock, sink = make_line()
    line.start()
    for _ in range(5):
        line.cycle()
    assert line.quality.produced == 0 or all(p["status"] == "DEFECTIVE" for p in sink.parts)
    line.cycle()                                        # first marker leaves after 5 stations
    assert line.quality.produced >= 1


# ---- defects carry a reason --------------------------------------------
def ctx(temp=C.INK_TEMP_NOMINAL, seed=1):
    return StationContext(random.Random(seed), 0.0, temp, 1.0)


def test_hot_ink_overfills_with_reason():
    hot = ctx(temp=36.0)
    defects = []
    for i in range(50):
        defects += s2_fill(Marker(f"T{i}", 0.0), hot)
    assert defects, "hot ink should over-fill some reservoirs"
    d = defects[0]
    assert d.code == "OVER_FILLED" and d.station == "S2"
    assert "above the upper limit 2.10 ml" in d.reason and "ink temperature" in d.reason


def test_tip_force_limits():
    m = Marker("T1", 0.0)
    c = ctx()
    c.rng = random.Random(0)
    s3_tip(m, c)
    assert "tip_force" in m.measurements and "tip_depth" in m.measurements


def test_write_test_fails_on_low_fill():
    m = Marker("T1", 0.0, measurements={"fill_volume": 1.80, "tip_depth": 3.0})
    defects = s5_quality(m, ctx())
    assert any(d.code == "WRITE_TEST_FAILED" for d in defects)
    assert "continuous" in defects[0].reason


def test_every_defect_has_code_station_and_reason():
    line, clock, sink = make_line(seed=7)
    line.inject("heater")
    line.start()
    run(line, clock, 200)
    bad = [p for p in sink.parts if p["status"] == "DEFECTIVE"]
    assert bad
    for p in bad:
        d = p["defects"][0]
        assert d["code"] and d["station"] in {"S1", "S2", "S3", "S4", "S5"} and len(d["reason"]) > 15


# ---- faults ---------------------------------------------------------------
def test_jam_fault_scraps_part_and_needs_reset():
    line, clock, _ = make_line()
    line.start()
    run(line, clock, 5)
    line.inject("jam")
    assert line.state == MachineState.FAULTED
    assert not line.start()["ok"]
    before = line.quality.defective
    assert line.reset()["ok"] and line.state == MachineState.IDLE
    assert line.quality.defective == before + 1
    assert line.quality.by_code["JAM_SCRAP"] == 1


def test_overheat_trips_and_blocks_reset_until_cool():
    line, clock, sink = make_line()
    line.inject("fan")
    line.start()
    for _ in range(1200):                               # run until the trip
        run(line, clock, 0.1)
        if line.state == MachineState.FAULTED:
            break
    assert line.state == MachineState.FAULTED and line.active_fault.code == "OVERTEMP"
    res = line.reset()
    assert not res["ok"] and "wait" in res["message"]
    run(line, clock, 60)                                # cools while stopped
    assert line.motor_temp < C.MOTOR_TEMP_RESET_MAX
    assert line.reset()["ok"]
    assert any(f["code"] == "OVERTEMP" and f["active"] for f in sink.faults)


def test_ink_empty_needs_refill():
    line, clock, _ = make_line()
    line.inject("ink_low")
    line.start()
    run(line, clock, 20)
    assert line.active_fault.code == "INK_EMPTY"
    assert not line.reset()["ok"]
    assert line.refill_ink()["ok"]
    assert line.reset()["ok"]


def test_estop():
    line, clock, _ = make_line()
    line.start()
    line.emergency_stop()
    assert line.state == MachineState.FAULTED and line.active_fault.code == "ESTOP"


# ---- QC and CMMS ----------------------------------------------------------
def test_quality_summary_and_capability():
    line, clock, _ = make_line()
    line.start()
    run(line, clock, 120)
    q = line.quality.summary()
    assert q["produced"] == q["good"] + q["defective"]
    cap = {r["parameter"]: r for r in q["capability"]}
    assert cap["fill_volume"]["cpk"] is not None and cap["fill_volume"]["cpk"] > 0.8


def test_preventive_work_order_raised_and_completed():
    line, clock, _ = make_line()
    line.cmms.cycles_since_pm["S2"] = C.PM_INTERVAL_CYCLES["S2"] - 1
    line.start()
    run(line, clock, 10)
    wos = [w for w in line.cmms.work_orders if w.kind == "PREVENTIVE" and w.station == "S2"]
    assert len(wos) == 1
    assert line.complete_work_order(wos[0].id)["ok"]
    assert line.cmms.cycles_since_pm["S2"] < 20


def test_corrective_work_order_on_fault_and_mttr():
    line, clock, _ = make_line()
    line.start()
    run(line, clock, 3)
    line.inject("jam")
    clock.t += 30
    line.reset()
    assert any(w.kind == "CORRECTIVE" for w in line.cmms.work_orders)
    assert line.cmms.mttr_s() == pytest.approx(30, abs=0.5)


def test_hmi_api():
    from hmi.app import create_app
    line, clock, _ = make_line()
    app = create_app(line, start_runner=False)
    c = app.test_client()
    assert c.get("/").status_code == 200
    assert c.post("/api/command/start").get_json()["ok"]
    assert c.get("/api/status").get_json()["state"] == "RUNNING"
    assert c.post("/api/command/nope").status_code == 404
    assert c.post("/api/speed", json={"cycle_time": "x"}).status_code == 400
    assert c.post("/api/speed", json={"cycle_time": 0.5}).get_json()["ok"]
