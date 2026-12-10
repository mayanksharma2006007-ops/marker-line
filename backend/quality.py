"""Quality control module: yield, defect Pareto and process capability."""
import statistics
from collections import Counter, deque
from typing import Deque, Dict, List

from . import config as C
from .models import Defect, Marker

SPC_SPECS = {
    "fill_volume": C.FILL_VOLUME,
    "tip_force": C.TIP_FORCE,
    "tip_depth": C.TIP_DEPTH,
    "cap_force": C.CAP_FORCE,
    "body_length": C.BODY_LENGTH,
}


class QualityControl:
    def __init__(self, window: int = 500):
        self.window = window
        self.reset()

    def reset(self) -> None:
        self.good = 0
        self.defective = 0
        self.by_code: Counter = Counter()
        self.by_station: Counter = Counter()
        self.recent_defects: Deque[Defect] = deque(maxlen=200)
        self.samples: Dict[str, Deque[float]] = {k: deque(maxlen=self.window) for k in SPC_SPECS}

    def record(self, marker: Marker) -> None:
        for key in SPC_SPECS:
            if key in marker.measurements:
                self.samples[key].append(marker.measurements[key])
        if marker.is_defective:
            self.defective += 1
            # the first defect is the reject reason; all are counted for the Pareto
            for d in marker.defects:
                self.by_code[d.code] += 1
                self.by_station[d.station] += 1
                self.recent_defects.appendleft(d)
        else:
            self.good += 1

    @property
    def produced(self) -> int:
        return self.good + self.defective

    @property
    def yield_pct(self) -> float:
        return 100.0 * self.good / self.produced if self.produced else 100.0

    def pareto(self) -> List[dict]:
        total = sum(self.by_code.values())
        out, running = [], 0
        for code, n in self.by_code.most_common():
            running += n
            out.append({"code": code, "count": n, "cumulative_pct": round(100 * running / total, 1)})
        return out

    def capability(self) -> List[dict]:
        """Mean, spread and Cpk of each measured parameter (needs 30+ samples)."""
        rows = []
        for key, spec in SPC_SPECS.items():
            data = list(self.samples[key])
            if len(data) < 30:
                rows.append({"parameter": key, "unit": spec.unit, "n": len(data),
                             "mean": None, "std": None, "cpk": None})
                continue
            mean = statistics.fmean(data)
            std = statistics.stdev(data)
            cpk = min(spec.high - mean, mean - spec.low) / (3 * std) if std > 0 else None
            rows.append({"parameter": key, "unit": spec.unit, "n": len(data),
                         "mean": round(mean, 3), "std": round(std, 4),
                         "cpk": round(cpk, 2) if cpk is not None else None,
                         "lsl": spec.low, "usl": spec.high})
        return rows

    def summary(self) -> dict:
        return {
            "produced": self.produced,
            "good": self.good,
            "defective": self.defective,
            "yield_pct": round(self.yield_pct, 2),
            "by_station": dict(self.by_station),
            "pareto": self.pareto(),
            "capability": self.capability(),
            "recent_defects": [d.to_dict() for d in list(self.recent_defects)[:50]],
        }
