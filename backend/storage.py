"""Storage back-ends. The line calls write_machine, write_part and write_fault.

InfluxSink sends the data to InfluxDB 2.x, where Grafana reads it.
MemorySink keeps it in lists and is used by the tests.
"""
import logging
import os
from typing import List

from .models import STATE_CODES, Fault, Marker

log = logging.getLogger("storage")
LINE_TAG = os.getenv("LINE_ID", "marker-line-1")


class MemorySink:
    def __init__(self):
        self.machine: List[dict] = []
        self.parts: List[dict] = []
        self.faults: List[dict] = []

    def write_machine(self, line) -> None:
        self.machine.append({"state": line.state.value, "motor_temp": line.motor_temp,
                             "produced": line.quality.produced})

    def write_part(self, marker: Marker) -> None:
        self.parts.append(marker.to_dict())

    def write_fault(self, fault: Fault, active: bool) -> None:
        self.faults.append({**fault.to_dict(), "active": active})

    @property
    def connected(self) -> bool:
        return True


class InfluxSink:
    """Writes points to InfluxDB with the official client, in batches.

    If InfluxDB is down the line keeps running; failed batches are logged and
    the HMI shows the database as disconnected.
    """

    def __init__(self, url: str, token: str, org: str, bucket: str):
        from influxdb_client import InfluxDBClient, WriteOptions
        self.bucket, self.org = bucket, org
        self.client = InfluxDBClient(url=url, token=token, org=org, timeout=5000)
        self._ok = True
        self.write_api = self.client.write_api(
            write_options=WriteOptions(batch_size=200, flush_interval=1000,
                                       retry_interval=2000, max_retries=2),
            success_callback=self._on_success, error_callback=self._on_error,
            retry_callback=self._on_error)

    # callbacks run in the client's writer thread
    def _on_success(self, conf, data):
        self._ok = True

    def _on_error(self, conf, data, exception):
        if self._ok:
            log.warning("InfluxDB write failed: %s", exception)
        self._ok = False

    @property
    def connected(self) -> bool:
        return self._ok

    def _write(self, point) -> None:
        try:
            self.write_api.write(bucket=self.bucket, org=self.org, record=point)
        except Exception as exc:          # never stop the line for a DB problem
            self._on_error(None, None, exc)

    def write_machine(self, line) -> None:
        from influxdb_client import Point
        q = line.quality
        p = (Point("machine").tag("line", LINE_TAG)
             .field("state", line.state.value)
             .field("state_code", STATE_CODES[line.state])
             .field("motor_temp", float(line.motor_temp))
             .field("ink_temp", float(line.ink_temp))
             .field("ink_level_pct", float(line.ink_level_pct))
             .field("cycle_time", float(line.cycle_time))
             .field("rate_per_min", float(line.rate_per_min()))
             .field("produced", q.produced)
             .field("good", q.good)
             .field("defective", q.defective)
             .field("yield_pct", float(q.yield_pct))
             .field("open_work_orders",
                    sum(1 for w in line.cmms.work_orders if w.status == "OPEN")))
        self._write(p)

    def write_part(self, marker: Marker) -> None:
        from influxdb_client import Point
        first = marker.defects[0] if marker.defects else None
        p = (Point("part").tag("line", LINE_TAG)
             .tag("status", marker.status)
             .tag("station", first.station if first else "OUT")
             .tag("defect_code", first.code if first else "NONE")
             .field("serial", marker.serial)
             .field("reason", first.reason if first else "")
             .field("good", 0 if first else 1))
        for k, v in marker.measurements.items():
            p = p.field(k, float(v))
        self._write(p)

    def write_fault(self, fault: Fault, active: bool) -> None:
        from influxdb_client import Point
        p = (Point("fault").tag("line", LINE_TAG)
             .tag("code", fault.code).tag("station", fault.station or "LINE")
             .field("active", 1 if active else 0)
             .field("message", fault.message))
        self._write(p)

    def close(self) -> None:
        try:
            self.write_api.close()
            self.client.close()
        except Exception:
            pass


def sink_from_env():
    """InfluxSink when INFLUX_TOKEN is set, otherwise None (HMI only)."""
    token = os.getenv("INFLUX_TOKEN")
    if not token:
        log.warning("INFLUX_TOKEN not set: running without InfluxDB")
        return None
    return InfluxSink(os.getenv("INFLUX_URL", "http://localhost:8086"), token,
                      os.getenv("INFLUX_ORG", "srh"), os.getenv("INFLUX_BUCKET", "production"))
