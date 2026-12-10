# Ink marker production line

A Python simulation of a five-station assembly line for ink markers. It was built for the
SRH Advanced Programming project (Applied Mechatronics). The line assembles the four components of a marker
(body, ink reservoir, felt tip and cap) and checks every unit. When a marker is defective
the backend records **which station rejected it, the defect code and the reason in plain
words**, for example:

> `S2 OVER_FILLED` Reservoir over-filled: fill volume 2.14 ml is above the upper limit 2.10 ml (ink temperature 35.4 °C outside 20-30 °C)

| Part | Technology | Where |
|---|---|---|
| Backend: line logic, state machine, defects, faults | Python 3 | `backend/` |
| Frontend: HMI with Start, Stop, Reset, E-stop, state and fault display | Flask, HTML, CSS, JavaScript | `hmi/` |
| Database | InfluxDB 2.7 | `docker-compose.yml` |
| Dashboard | Grafana 11 (provisioned) | `grafana/` |
| Optional modules | Quality control (Pareto, Cpk) and CMMS (work orders, MTBF, MTTR) | `backend/quality.py`, `backend/cmms.py` |
| Tests | pytest, 15 tests | `tests/` |

## The line

| Station | Operation | Checks (limits in `backend/config.py`) |
|---|---|---|
| S1 | Body feed and inspection | body length 120 ± 0.5 mm, camera crack check |
| S2 | Ink reservoir filling | fill volume 2.00 ± 0.10 ml, depends on ink temperature (set-point 25 °C) |
| S3 | Tip insertion | press force 40–60 N, seating depth 3.0 ± 0.2 mm |
| S4 | Cap fitting | snap force 8–15 N, alignment sensor |
| S5 | Final quality control | write test (≥ 95 % continuous line) and leak test |

The machine states are `IDLE`, `RUNNING`, `STOPPED` and `FAULTED`. The faults are a tip press jam,
motor over-temperature (trip at 75 °C), an empty ink tank and the emergency stop. Reset only
clears a fault when it is safe: the motor must have cooled below 55 °C, and the ink tank must have been refilled.

## Run it

You need Docker Desktop.

```bash
cp .env.example .env        # then put your own passwords and token in .env
docker compose up -d --build
```

| Service | Address |
|---|---|
| HMI | http://localhost:5000 |
| Grafana dashboard "Ink marker line" | http://localhost:3000 (viewer access without login; admin password from `.env`) |
| InfluxDB | http://localhost:8086 |

All ports are bound to `127.0.0.1` only.

### Without Docker (HMI only, no database)

```bash
pip install -r requirements-dev.txt
python -m hmi.app
python -m pytest -q
```

## Data written to InfluxDB

| Measurement | Tags | Fields |
|---|---|---|
| `machine` (every second and on each state change) | `line` | `state`, `state_code`, `motor_temp`, `ink_temp`, `ink_level_pct`, `cycle_time`, `rate_per_min`, `produced`, `good`, `defective`, `yield_pct`, `open_work_orders` |
| `part` (every finished marker) | `line`, `status`, `station`, `defect_code` | `serial`, `reason`, `good`, and all measurements |
| `fault` | `line`, `code`, `station` | `active`, `message` |

## Demonstrating faults

Use the **Simulate a disturbance** panel on the HMI:

- **Tip press jam:** the line faults at once. Reset scraps the jammed marker, and the scrapped part is logged as a defect.
- **Cooling fan failure:** the motor heats up, gives a warning at 60 °C and trips at 75 °C.
- **Ink heater stuck on:** warm ink over-fills the reservoirs, so S2 rejects them with the reason.
- **Ink tank leak:** the tank empties. Refill it, then Reset.
