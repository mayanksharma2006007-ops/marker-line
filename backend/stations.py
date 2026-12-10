"""The five assembly stations.

Each station measures the marker it is holding, stores the measurements on the
marker and returns the defects it found. A defect always carries a code, the
measured value, the limit it broke and a plain-language reason, so the HMI and
the database can say exactly why a marker was rejected.
"""
import random
from dataclasses import dataclass
from typing import List

from . import config as C
from .models import Defect, Marker


@dataclass
class StationContext:
    """Conditions on the line when a station works on a marker."""
    rng: random.Random
    now: float
    ink_temp: float          # °C
    wear: float              # spread multiplier from maintenance wear (1.0 = fresh)


def _measure(ctx: StationContext, spec: C.Spec, shift: float = 0.0) -> float:
    return ctx.rng.gauss(spec.nominal + shift, spec.sigma * ctx.wear)


def _limit_defect(marker: Marker, station: str, spec: C.Spec, value: float,
                  low_code: str, high_code: str, low_text: str, high_text: str,
                  now: float, extra: str = "") -> List[Defect]:
    if value < spec.low:
        reason = (f"{low_text}: {spec.name.replace('_', ' ')} {value:.2f} {spec.unit} "
                  f"is below the lower limit {spec.low:.2f} {spec.unit}{extra}")
        return [Defect(marker.serial, station, low_code, reason, round(value, 3),
                       f">= {spec.low} {spec.unit}", now)]
    if value > spec.high:
        reason = (f"{high_text}: {spec.name.replace('_', ' ')} {value:.2f} {spec.unit} "
                  f"is above the upper limit {spec.high:.2f} {spec.unit}{extra}")
        return [Defect(marker.serial, station, high_code, reason, round(value, 3),
                       f"<= {spec.high} {spec.unit}", now)]
    return []


def s1_body(marker: Marker, ctx: StationContext) -> List[Defect]:
    """Body feed: measure the moulded barrel and look for cracks."""
    length = _measure(ctx, C.BODY_LENGTH)
    marker.measurements["body_length"] = length
    defects = _limit_defect(marker, "S1", C.BODY_LENGTH, length,
                            "BODY_SHORT", "BODY_LONG",
                            "Body too short", "Body too long", ctx.now)
    if ctx.rng.random() < C.BODY_CRACK_PROBABILITY:
        defects.append(Defect(marker.serial, "S1", "BODY_CRACKED",
                              "Body cracked: camera found a crack in the barrel wall",
                              None, "no visible crack", ctx.now))
    return defects


def s2_fill(marker: Marker, ctx: StationContext) -> List[Defect]:
    """Fill the ink reservoir. Ink that is too warm or cold fills inaccurately."""
    temp_off = ctx.ink_temp - C.INK_TEMP_NOMINAL
    # warm ink is thinner and over-fills, cold ink is thicker and under-fills
    volume = _measure(ctx, C.FILL_VOLUME, shift=C.FILL_ERROR_PER_DEGC * temp_off)
    marker.measurements["fill_volume"] = volume
    marker.measurements["ink_temp"] = ctx.ink_temp
    extra = ""
    lo, hi = C.INK_TEMP_RANGE
    if not lo <= ctx.ink_temp <= hi:
        extra = f" (ink temperature {ctx.ink_temp:.1f} °C outside {lo:.0f}-{hi:.0f} °C)"
    return _limit_defect(marker, "S2", C.FILL_VOLUME, volume,
                         "UNDER_FILLED", "OVER_FILLED",
                         "Reservoir under-filled", "Reservoir over-filled", ctx.now, extra)


def s3_tip(marker: Marker, ctx: StationContext) -> List[Defect]:
    """Press the felt tip into the body: check press force and seating depth."""
    force = _measure(ctx, C.TIP_FORCE)
    depth = _measure(ctx, C.TIP_DEPTH)
    marker.measurements["tip_force"] = force
    marker.measurements["tip_depth"] = depth
    defects = _limit_defect(marker, "S3", C.TIP_FORCE, force,
                            "TIP_LOOSE", "TIP_CRUSHED",
                            "Tip loose (press force too low)",
                            "Tip crushed (press force too high)", ctx.now)
    defects += _limit_defect(marker, "S3", C.TIP_DEPTH, depth,
                             "TIP_SHALLOW", "TIP_DEEP",
                             "Tip not seated", "Tip pushed in too far", ctx.now)
    return defects


def s4_cap(marker: Marker, ctx: StationContext) -> List[Defect]:
    """Fit the cap: check the snap-fit force and alignment."""
    force = _measure(ctx, C.CAP_FORCE)
    marker.measurements["cap_force"] = force
    defects = _limit_defect(marker, "S4", C.CAP_FORCE, force,
                            "CAP_LOOSE", "CAP_TOO_TIGHT",
                            "Cap loose (snap force too low)",
                            "Cap too tight (snap force too high)", ctx.now)
    if ctx.rng.random() < C.CAP_MISALIGN_PROBABILITY:
        defects.append(Defect(marker.serial, "S4", "CAP_MISALIGNED",
                              "Cap misaligned: proximity sensor saw the cap off-axis",
                              None, "cap on axis", ctx.now))
    return defects


def s5_quality(marker: Marker, ctx: StationContext) -> List[Defect]:
    """Final check: draw a test line and run a leak test.

    The test line depends on what happened upstream: a low fill or a badly
    seated tip gives a broken line even when each value was inside its limit.
    """
    fill = marker.measurements.get("fill_volume", C.FILL_VOLUME.nominal)
    depth = marker.measurements.get("tip_depth", C.TIP_DEPTH.nominal)
    continuity = (99.5
                  - 40.0 * max(0.0, 1.96 - fill)
                  - 12.0 * abs(depth - C.TIP_DEPTH.nominal)
                  + ctx.rng.gauss(0, 0.8))
    continuity = min(100.0, continuity)
    marker.measurements["line_continuity"] = continuity
    defects = []
    if continuity < C.LINE_CONTINUITY_MIN_PCT:
        defects.append(Defect(
            marker.serial, "S5", "WRITE_TEST_FAILED",
            f"Write test failed: test line only {continuity:.1f} % continuous "
            f"(minimum {C.LINE_CONTINUITY_MIN_PCT:.0f} %), fill {fill:.2f} ml, tip depth {depth:.2f} mm",
            round(continuity, 2), f">= {C.LINE_CONTINUITY_MIN_PCT} %", ctx.now))
    if ctx.rng.random() < C.LEAK_PROBABILITY:
        defects.append(Defect(marker.serial, "S5", "LEAK_DETECTED",
                              "Leak test failed: pressure decay above limit, ink can escape",
                              None, "no pressure decay", ctx.now))
    return defects


STATION_FUNCTIONS = {
    "S1": s1_body,
    "S2": s2_fill,
    "S3": s3_tip,
    "S4": s4_cap,
    "S5": s5_quality,
}
