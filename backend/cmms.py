"""Computerised maintenance management (CMMS) module.

Tracks cycles per station, raises preventive work orders when a station passes
its maintenance interval, raises corrective work orders when a fault happens,
and works out MTBF and MTTR from the fault history.
"""
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

from . import config as C


@dataclass
class WorkOrder:
    id: int
    station: str
    kind: str            # PREVENTIVE or CORRECTIVE
    description: str
    created_at: float
    status: str = "OPEN"  # OPEN or DONE
    completed_at: Optional[float] = None

    def to_dict(self) -> dict:
        return asdict(self)


class Maintenance:
    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.cycles_since_pm: Dict[str, int] = {s: 0 for s, _ in C.STATIONS}
        self.total_cycles: Dict[str, int] = {s: 0 for s, _ in C.STATIONS}
        self.work_orders: List[WorkOrder] = []
        self._next_id = 1
        self.run_seconds = 0.0
        self.fault_count = 0
        self.repair_seconds: List[float] = []

    # ---- wear and preventive maintenance -------------------------------
    def wear_factor(self, station: str) -> float:
        """1.0 after maintenance; grows as a station runs past its interval."""
        over = max(0, self.cycles_since_pm[station] - C.PM_INTERVAL_CYCLES[station])
        return 1.0 + C.WEAR_DRIFT_PER_1000 * over / 1000.0

    def count_cycle(self, station: str, now: float) -> Optional[WorkOrder]:
        self.cycles_since_pm[station] += 1
        self.total_cycles[station] += 1
        if (self.cycles_since_pm[station] >= C.PM_INTERVAL_CYCLES[station]
                and not self._open(station, "PREVENTIVE")):
            return self._create(station, "PREVENTIVE",
                                f"Preventive maintenance due after "
                                f"{C.PM_INTERVAL_CYCLES[station]} cycles", now)
        return None

    # ---- corrective maintenance ----------------------------------------
    def fault_raised(self, station: Optional[str], message: str, now: float) -> WorkOrder:
        self.fault_count += 1
        return self._create(station or "LINE", "CORRECTIVE", message, now)

    def fault_cleared(self, raised_at: float, now: float) -> None:
        self.repair_seconds.append(now - raised_at)

    def complete(self, wo_id: int, now: float) -> Optional[WorkOrder]:
        for wo in self.work_orders:
            if wo.id == wo_id and wo.status == "OPEN":
                wo.status = "DONE"
                wo.completed_at = now
                if wo.kind == "PREVENTIVE" and wo.station in self.cycles_since_pm:
                    self.cycles_since_pm[wo.station] = 0
                return wo
        return None

    # ---- reporting -------------------------------------------------------
    def _open(self, station: str, kind: str) -> bool:
        return any(w.station == station and w.kind == kind and w.status == "OPEN"
                   for w in self.work_orders)

    def _create(self, station: str, kind: str, text: str, now: float) -> WorkOrder:
        wo = WorkOrder(self._next_id, station, kind, text, now)
        self._next_id += 1
        self.work_orders.append(wo)
        return wo

    def mtbf_s(self) -> Optional[float]:
        return self.run_seconds / self.fault_count if self.fault_count else None

    def mttr_s(self) -> Optional[float]:
        return sum(self.repair_seconds) / len(self.repair_seconds) if self.repair_seconds else None

    def summary(self) -> dict:
        return {
            "stations": [
                {"station": s, "name": name,
                 "cycles_since_pm": self.cycles_since_pm[s],
                 "pm_interval": C.PM_INTERVAL_CYCLES[s],
                 "pm_due_pct": round(100 * self.cycles_since_pm[s] / C.PM_INTERVAL_CYCLES[s], 1),
                 "wear_factor": round(self.wear_factor(s), 3),
                 "total_cycles": self.total_cycles[s]}
                for s, name in C.STATIONS
            ],
            "work_orders": [w.to_dict() for w in reversed(self.work_orders[-50:])],
            "open_work_orders": sum(1 for w in self.work_orders if w.status == "OPEN"),
            "fault_count": self.fault_count,
            "mtbf_s": round(self.mtbf_s(), 1) if self.mtbf_s() else None,
            "mttr_s": round(self.mttr_s(), 1) if self.mttr_s() else None,
        }
