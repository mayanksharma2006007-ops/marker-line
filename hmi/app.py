"""HMI web server: serves the operator screen and a small JSON API.

Run:  python -m hmi.app       (then open http://localhost:5000)
"""
import atexit
import logging
import os

from flask import Flask, jsonify, render_template, request

from backend.line import LineRunner, ProductionLine
from backend.storage import sink_from_env


def create_app(line: ProductionLine = None, start_runner: bool = True) -> Flask:
    app = Flask(__name__)
    line = line or ProductionLine()
    sink = sink_from_env() if start_runner else None
    if sink:
        line.sinks.append(sink)
        atexit.register(sink.close)
    if start_runner:
        runner = LineRunner(line)
        runner.start()
        atexit.register(runner.shutdown)
    app.config["LINE"] = line
    app.config["SINK"] = sink
    grafana_url = os.getenv("GRAFANA_PUBLIC_URL", "http://localhost:3000/d/marker-line")

    @app.get("/")
    def index():
        return render_template("index.html", grafana_url=grafana_url)

    @app.get("/api/status")
    def status():
        snap = line.snapshot()
        snap["database"] = ("connected" if sink and sink.connected
                            else "error" if sink else "off")
        return jsonify(snap)

    commands = {
        "start": line.start,
        "stop": line.stop,
        "reset": line.reset,
        "estop": line.emergency_stop,
        "refill": line.refill_ink,
    }

    @app.post("/api/command/<name>")
    def command(name):
        fn = commands.get(name)
        if fn is None:
            return jsonify(ok=False, message=f"Unknown command '{name}'"), 404
        return jsonify(fn())

    @app.post("/api/speed")
    def speed():
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(line.set_speed(float(body.get("cycle_time"))))
        except (TypeError, ValueError):
            return jsonify(ok=False, message="cycle_time must be a number of seconds"), 400

    @app.post("/api/inject/<kind>")
    def inject(kind):
        return jsonify(line.inject(kind))

    @app.post("/api/workorders/<int:wo_id>/complete")
    def complete(wo_id):
        return jsonify(line.complete_work_order(wo_id))

    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    port = int(os.getenv("PORT", "5000"))
    create_app().run(host=os.getenv("HOST", "127.0.0.1"), port=port, threaded=True)
