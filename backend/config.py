"""Process parameters, tolerances and limits for the ink-marker assembly line.

Every number the quality checks use lives here, so a reviewer can see each
tolerance in one place and the report can quote them from one source.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Spec:
    """A measured quantity with a nominal value, a process spread and limits."""
    name: str
    unit: str
    nominal: float
    sigma: float          # normal process spread (1 standard deviation)
    low: float            # lower specification limit
    high: float           # upper specification limit

    def in_spec(self, value: float) -> bool:
        return self.low <= value <= self.high


# Station 1: body feeding and inspection
BODY_LENGTH = Spec("body_length", "mm", 120.0, 0.18, 119.5, 120.5)
BODY_CRACK_PROBABILITY = 0.008          # chance a moulded body arrives cracked

# Station 2: ink reservoir filling
FILL_VOLUME = Spec("fill_volume", "ml", 2.00, 0.03, 1.90, 2.10)
INK_TEMP_NOMINAL = 25.0                 # degC, heater set-point for the ink
INK_TEMP_RANGE = (20.0, 30.0)           # outside this the viscosity is wrong
FILL_ERROR_PER_DEGC = 0.012             # ml of extra fill error per degC off nominal
INK_TANK_CAPACITY_ML = 1000.0
INK_TANK_LOW_PCT = 10.0                 # warning level
INK_TANK_EMPTY_PCT = 2.0                # machine faults below this

# Station 3: tip insertion
TIP_FORCE = Spec("tip_force", "N", 50.0, 3.0, 40.0, 60.0)
TIP_DEPTH = Spec("tip_depth", "mm", 3.00, 0.06, 2.80, 3.20)

# Station 4: cap fitting
CAP_FORCE = Spec("cap_force", "N", 11.5, 1.1, 8.0, 15.0)
CAP_MISALIGN_PROBABILITY = 0.006

# Station 5: final quality control (write test and leak test)
LINE_CONTINUITY_MIN_PCT = 95.0          # % of the test line that must be inked
LEAK_PROBABILITY = 0.004

# Machine (motor and press) temperature model
AMBIENT_TEMP = 22.0
MOTOR_TEMP_WARN = 60.0
MOTOR_TEMP_TRIP = 75.0                  # over-temperature fault
MOTOR_TEMP_RESET_MAX = 55.0             # must cool below this before a reset
HEAT_PER_CYCLE = 0.35                   # °C gained per cycle while running
COOLING_RATE = 0.04                     # fraction of (T - ambient) lost per second

# Random machine faults (per cycle while running)
JAM_PROBABILITY = 0.0012

# Timing
DEFAULT_CYCLE_TIME_S = 1.0              # one marker leaves the line per cycle
MIN_CYCLE_TIME_S = 0.2
MAX_CYCLE_TIME_S = 3.0

# Maintenance (CMMS): preventive maintenance interval per station, in cycles
PM_INTERVAL_CYCLES = {
    "S1": 1500,
    "S2": 800,
    "S3": 1000,
    "S4": 1200,
    "S5": 2000,
}
WEAR_DRIFT_PER_1000 = 0.5               # sigma multiplier added per 1000 cycles since PM

STATIONS = [
    ("S1", "Body feed and inspection"),
    ("S2", "Ink reservoir filling"),
    ("S3", "Tip insertion"),
    ("S4", "Cap fitting"),
    ("S5", "Final quality control"),
]
