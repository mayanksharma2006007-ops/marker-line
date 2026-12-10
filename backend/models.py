"""Data types shared by the line, the quality module, the CMMS and storage."""
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Dict, List, Optional


class MachineState(str, Enum):
    IDLE = "IDLE"          # powered, ready, counters may be zero
    RUNNING = "RUNNING"    # producing markers
    STOPPED = "STOPPED"    # stopped by the operator, can restart
    FAULTED = "FAULTED"    # stopped by a fault, needs Reset


STATE_CODES = {  # numeric codes for Grafana's state timeline
    MachineState.IDLE: 0,
    MachineState.RUNNING: 1,
    MachineState.STOPPED: 2,
    MachineState.FAULTED: 3,
}


@dataclass
class Defect:
    serial: str
    station: str
    code: str
    reason: str            # plain-language explanation shown on the HMI
    value: Optional[float]
    limit: Optional[str]
    timestamp: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Marker:
    serial: str
    started_at: float
    measurements: Dict[str, float] = field(default_factory=dict)
    defects: List[Defect] = field(default_factory=list)
    status: str = "IN_PROCESS"   # IN_PROCESS, GOOD, DEFECTIVE

    @property
    def is_defective(self) -> bool:
        return bool(self.defects)

    def to_dict(self) -> dict:
        return {
            "serial": self.serial,
            "status": self.status,
            "measurements": {k: round(v, 3) for k, v in self.measurements.items()},
            "defects": [d.to_dict() for d in self.defects],
        }


@dataclass
class Fault:
    code: str
    message: str
    station: Optional[str]
    timestamp: float
    cleared_at: Optional[float] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Event:
    timestamp: float
    level: str        # INFO, WARNING, ALARM
    message: str

    def to_dict(self) -> dict:
        return asdict(self)
