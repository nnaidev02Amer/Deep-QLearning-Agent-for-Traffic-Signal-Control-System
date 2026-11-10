"""Live backend for the traffic-management dashboard.

One background worker owns the single SUMO/TraCI connection and runs the *real* DQN control loop
(same logic as ``tlcs.episode.run_episode``). After every simulation step it publishes a snapshot
(actual SUMO vehicles, actual signal state, KPIs) which the dashboard receives over Server-Sent
Events (``/api/stream``). Nothing displayed is synthesised.

Run from anywhere:  python -m backend.server   ->  http://127.0.0.1:5000
"""

import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
import traci
from flask import Flask, Response, jsonify, request, send_from_directory

from tlcs.agent import Agent
from tlcs.constants import ACTION_TO_TL_PHASE, INCOMING_EDGES, NUM_ACTIONS, TRAFFIC_LIGHT_ID
from tlcs.env import Environment
from tlcs.settings import load_training_settings

ROOT = Path(__file__).resolve().parents[1]
MODEL_ROOT = ROOT / "models"
FRONTEND_DIR = ROOT / "frontend"
SUMOCFG = ROOT / "simulation" / "sumo_config.sumocfg"
NET_FILE = ROOT / "simulation" / "environment.net.xml"
os.chdir(ROOT)  # the route generator writes to a cwd-relative path

app = Flask(__name__)

PHASE_NAMES = {
    0: "North-South Straight/Right",
    1: "North-South Yellow",
    2: "North-South Left",
    3: "North-South Left Yellow",
    4: "East-West Straight/Right",
    5: "East-West Yellow",
    6: "East-West Left",
    7: "East-West Left Yellow",
}
ACTION_NAMES = {
    0: "NS Straight/Right",
    1: "NS Left",
    2: "EW Straight/Right",
    3: "EW Left",
}
EDGE_LABEL = {"N2TL": "North", "S2TL": "South", "E2TL": "East", "W2TL": "West"}

DEFAULT_CONFIG: dict[str, Any] = {
    "controller": "ai",  # "ai" = trained DQN, "fixed" = cyclic baseline for comparison
    "model": "medium_training",
    "max_steps": 600,
    "n_cars": 100,
    "seed": 10000,
    "turn_chance": 0.25,
    "green_duration": 10,
    "yellow_duration": 4,
    "speed": 10,  # simulation steps per wall-clock second, 0 = as fast as possible
    "sumo_gui": False,  # also open the native SUMO-GUI window
}


class StopSimulation(Exception):  # noqa: N818
    """Raised inside the step callback to abort a running episode."""


class FixedCycleAgent:
    """Baseline for comparison only (selected explicitly in the dashboard)."""

    def __init__(self) -> None:
        self.next_action = 0

    def choose_action(self, _state: np.ndarray) -> int:
        action = self.next_action
        self.next_action = (self.next_action + 1) % NUM_ACTIONS
        return action


class Hub:
    """Shared, thread-safe simulation state + append-only logs consumed by SSE clients."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.worker: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.speed = float(DEFAULT_CONFIG["speed"])
        self.runs: list[dict[str, Any]] = []  # summaries of finished runs
        self.reset()

    def reset(self) -> None:
        with self.cond:
            self.status = "idle"  # idle|starting|running|paused|completed|stopped|error
            self.error: str | None = None
            self.config: dict[str, Any] = dict(DEFAULT_CONFIG)
            self.snapshot: dict[str, Any] = {}
            self.series: list[dict[str, Any]] = []
            self.decisions: list[dict[str, Any]] = []
            self.seq = 0
            self.run_id = getattr(self, "run_id", 0) + 1
            self.cond.notify_all()

    def publish(self, snapshot: dict[str, Any] | None = None) -> None:
        with self.cond:
            if snapshot is not None:
                self.snapshot = snapshot
            self.seq += 1
            self.cond.notify_all()

    def set_status(self, status: str, error: str | None = None) -> None:
        with self.cond:
            self.status = status
            self.error = error
            self.seq += 1
            self.cond.notify_all()


hub = Hub()

# Serialises the start/reset lifecycle so a reset and a start can never interleave.
lifecycle_lock = threading.Lock()
RESET_JOIN_TIMEOUT = 10.0  # seconds to wait for the worker to exit on reset


# ---------------------------------------------------------------------------------------------
# Simulation worker
# ---------------------------------------------------------------------------------------------
class Runner:
    """Executes one episode and feeds the hub."""

    def __init__(self, config: dict[str, Any]) -> None:
        self.cfg = config
        self.vehicle_static: dict[str, dict[str, Any]] = {}
        self.arrived_total = 0
        self.departed_total = 0
        self.arrived_window: deque[int] = deque(maxlen=60)
        self.cum_queue = 0
        self.max_queue = 0
        self.speed_sum = 0.0
        self.speed_n = 0
        self.cum_reward = 0.0
        self.last_q: list[float] | None = None
        self.last_action: int | None = None
        self.action_counts = [0] * NUM_ACTIONS
        self.env: Environment | None = None

    # -- per step ------------------------------------------------------------------------------
    def on_step(self, env: Environment) -> None:
        if hub.stop_event.is_set():
            raise StopSimulation
        while hub.pause_event.is_set():
            if hub.stop_event.is_set():
                raise StopSimulation
            time.sleep(0.05)

        self.collect(env)

        speed = hub.speed
        if speed > 0:
            time.sleep(1.0 / speed)

    def collect(self, env: Environment) -> None:
        ids = traci.vehicle.getIDList()
        vehicles = []
        speeds = []
        for vid in ids:
            static = self.vehicle_static.get(vid)
            if static is None:
                static = {
                    "type": traci.vehicle.getTypeID(vid),
                    "length": round(traci.vehicle.getLength(vid), 2),
                    "width": round(traci.vehicle.getWidth(vid), 2),
                    "color": list(traci.vehicle.getColor(vid))[:3],
                }
                self.vehicle_static[vid] = static
            x, y = traci.vehicle.getPosition(vid)
            spd = traci.vehicle.getSpeed(vid)
            speeds.append(spd)
            vehicles.append(
                {
                    "id": vid,
                    "x": round(x, 2),
                    "y": round(y, 2),
                    "a": round(traci.vehicle.getAngle(vid), 1),
                    "v": round(spd, 2),
                    "w": round(traci.vehicle.getWaitingTime(vid), 1),
                    **static,
                }
            )

        arrived = traci.simulation.getArrivedNumber()
        self.arrived_total += arrived
        self.departed_total += traci.simulation.getDepartedNumber()
        self.arrived_window.append(arrived)

        queue_by_edge = {e: int(traci.edge.getLastStepHaltingNumber(e)) for e in INCOMING_EDGES}
        wait_by_edge = {e: round(traci.edge.getWaitingTime(e), 1) for e in INCOMING_EDGES}
        queue = sum(queue_by_edge.values())
        self.cum_queue += queue
        self.max_queue = max(self.max_queue, queue)
        mean_speed = float(np.mean(speeds)) if speeds else 0.0
        self.speed_sum += mean_speed
        self.speed_n += 1

        signal = traci.trafficlight.getRedYellowGreenState(TRAFFIC_LIGHT_ID)
        phase = traci.trafficlight.getPhase(TRAFFIC_LIGHT_ID)

        by_type: dict[str, int] = {}
        for v in vehicles:
            by_type[v["type"]] = by_type.get(v["type"], 0) + 1

        step = env.step
        point = {
            "t": step,
            "queue": queue,
            "wait": round(sum(wait_by_edge.values()), 1),
            "vehicles": len(vehicles),
            "speed": round(mean_speed, 2),
            "throughput": self.arrived_total,
            "q": queue_by_edge,
        }
        snapshot = {
            "step": step,
            "max_steps": env.max_steps,
            "signal": signal,
            "phase": phase,
            "phase_name": PHASE_NAMES.get(phase, f"Phase {phase}"),
            "vehicles": vehicles,
            "by_type": by_type,
            "queue_by_edge": queue_by_edge,
            "wait_by_edge": wait_by_edge,
            "kpi": {
                "vehicles": len(vehicles),
                "queue": queue,
                "max_queue": self.max_queue,
                "avg_queue": round(self.cum_queue / max(step, 1), 2),
                "cumulative_wait": self.cum_queue,
                "waiting_time": point["wait"],
                "mean_speed_kmh": round(mean_speed * 3.6, 1),
                "avg_speed_kmh": round(self.speed_sum / max(self.speed_n, 1) * 3.6, 1),
                "throughput": self.arrived_total,
                "throughput_per_min": sum(self.arrived_window),
                "departed": self.departed_total,
                "cum_reward": round(self.cum_reward, 1),
            },
            "action": self.last_action,
            "action_name": ACTION_NAMES.get(self.last_action) if self.last_action is not None else None,
            "q_values": self.last_q,
            "action_counts": self.action_counts,
        }
        with hub.cond:
            hub.series.append(point)
        hub.publish(snapshot)

    # -- episode -------------------------------------------------------------------------------
    def run(self) -> None:
        cfg = self.cfg
        if cfg["controller"] == "ai":
            model_dir = MODEL_ROOT / cfg["model"]
            agent: Agent | FixedCycleAgent = Agent(
                settings=load_training_settings(model_dir / "training_settings.yaml"),
                epsilon=0,  # pure exploitation of the trained policy
                model_path=model_dir,
            )
        else:
            agent = FixedCycleAgent()

        env = Environment(
            n_cars_generated=cfg["n_cars"],
            max_steps=cfg["max_steps"],
            yellow_duration=cfg["yellow_duration"],
            green_duration=cfg["green_duration"],
            turn_chance=cfg["turn_chance"],
            sumocfg_file=SUMOCFG,
            gui=cfg["sumo_gui"],
            step_callback=self.on_step,
        )
        self.env = env
        env.generate_routefile(seed=cfg["seed"])
        env.activate()
        activated = True
        hub.set_status("running")
        try:
            previous_wait = 0.0
            while not env.is_over():
                state = env.get_state()
                action = agent.choose_action(state)
                q_values = None
                if isinstance(agent, Agent):
                    q_values = [round(float(q), 3) for q in np.ravel(agent.model.predict_one(state))]
                self.last_action, self.last_q = action, q_values
                self.action_counts[action] += 1

                env.execute(action)  # fires on_step for every simulated second

                current_wait = env.get_cumulated_waiting_time()
                reward = previous_wait - current_wait  # identical to episode.run_episode
                previous_wait = current_wait
                self.cum_reward += reward
                with hub.cond:
                    hub.decisions.append(
                        {
                            "t": env.step,
                            "action": action,
                            "action_name": ACTION_NAMES[action],
                            "green_phase": ACTION_TO_TL_PHASE[action],
                            "reward": round(reward, 1),
                            "q": q_values,
                        }
                    )
                hub.publish()
            self.finish("completed")
        except StopSimulation:
            self.finish("stopped")
        finally:
            if activated:
                try:
                    traci.close()
                except Exception:  # noqa: BLE001
                    pass

    def finish(self, status: str) -> None:
        env_step = self.env.step if self.env else 0
        summary = {
            "run_id": hub.run_id,
            "controller": self.cfg["controller"],
            "model": self.cfg["model"] if self.cfg["controller"] == "ai" else None,
            "status": status,
            "steps": env_step,
            "seed": self.cfg["seed"],
            "n_cars": self.cfg["n_cars"],
            "avg_queue": round(self.cum_queue / max(env_step, 1), 2),
            "max_queue": self.max_queue,
            "cumulative_wait": self.cum_queue,
            "throughput": self.arrived_total,
            "cum_reward": round(self.cum_reward, 1),
            "avg_speed_kmh": round(self.speed_sum / max(self.speed_n, 1) * 3.6, 1),
        }
        with hub.cond:
            if env_step > 0:
                hub.runs.append(summary)
                hub.runs[:] = hub.runs[-20:]
        hub.set_status(status)


def worker(config: dict[str, Any]) -> None:
    try:
        Runner(config).run()
    except Exception as exc:  # noqa: BLE001
        hub.set_status("error", f"{type(exc).__name__}: {exc}")
        try:
            traci.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------
def list_models() -> list[dict[str, Any]]:
    models = []
    if MODEL_ROOT.exists():
        for d in sorted(MODEL_ROOT.iterdir()):
            if (d / "trained_model.pt").exists() and (d / "training_settings.yaml").exists():
                models.append({"name": d.name, "tests": sorted(p.name for p in d.iterdir() if p.is_dir())})
    return models


def read_series(path: Path) -> list[float]:
    if not path.exists():
        return []
    return [float(x) for x in re.split(r"\s+", path.read_text().strip()) if x]


def clean_config(body: dict[str, Any]) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    models = [m["name"] for m in list_models()]
    if models and cfg["model"] not in models:
        cfg["model"] = models[0]

    def num(key: str, lo: float, hi: float, cast: type) -> None:
        if key in body and body[key] not in (None, ""):
            val = cast(body[key])
            if not lo <= val <= hi:
                msg = f"{key} must be between {lo} and {hi}"
                raise ValueError(msg)
            cfg[key] = val

    num("max_steps", 60, 5400, int)
    num("n_cars", 10, 1500, int)
    num("seed", 0, 10**9, int)
    num("turn_chance", 0, 1, float)
    num("green_duration", 1, 60, int)
    num("yellow_duration", 1, 15, int)
    num("speed", 0, 200, float)
    if body.get("controller") in ("ai", "fixed"):
        cfg["controller"] = body["controller"]
    if "sumo_gui" in body:
        cfg["sumo_gui"] = bool(body["sumo_gui"])
    if "model" in body and body["model"]:
        if body["model"] not in models:
            msg = f"unknown model '{body['model']}'"
            raise ValueError(msg)
        cfg["model"] = body["model"]
    if cfg["controller"] == "ai" and not models:
        msg = "no trained model found in models/ - train one with `tlcs train` first"
        raise ValueError(msg)
    return cfg


def public_state() -> dict[str, Any]:
    with hub.cond:
        snap = hub.snapshot
        kpi = snap.get("kpi", {})
        return {
            "status": hub.status,
            "error": hub.error,
            "config": hub.config,
            "run_id": hub.run_id,
            # legacy fields kept for the original dashboard / scripts
            "vehicle_count": kpi.get("vehicles", 0),
            "queue_length": kpi.get("queue", 0),
            "traffic_light_phase": snap.get("phase_name", "Not started"),
            "phase_code": snap.get("phase"),
            "simulation_step": snap.get("step", 0),
            "max_steps": snap.get("max_steps", hub.config["max_steps"]),
            "waiting_time": kpi.get("waiting_time", 0),
            "current_action": snap.get("action_name"),
            "controller": "Deep Q-Learning AI" if hub.config["controller"] == "ai" else "Fixed-cycle baseline",
            "kpi": kpi,
        }


# ---------------------------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------------------------
@app.route("/")
def index() -> Response:
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.route("/frontend/<path:name>")
def dashboard_files(name: str) -> Response:
    return send_from_directory(FRONTEND_DIR, name)


@app.route("/api/health")
def health() -> Response:
    return jsonify({"message": "Traffic AI Live API", "status": "success"})


@app.route("/api/status")
def get_status() -> Response:
    return jsonify(public_state())


@app.route("/api/models")
def get_models() -> Response:
    return jsonify({"models": list_models(), "default": DEFAULT_CONFIG["model"], "defaults": DEFAULT_CONFIG})


@app.route("/api/training/<model>")
def get_training(model: str) -> Response:
    d = MODEL_ROOT / model
    if not d.is_dir() or ".." in model:
        return jsonify({"error": "unknown model"}), 404
    settings = {}
    if (d / "training_settings.yaml").exists():
        ts = load_training_settings(d / "training_settings.yaml")
        settings = ts.model_dump(mode="json")
    return jsonify(
        {
            "model": model,
            "reward": read_series(d / "plot_reward_data.txt"),
            "delay": read_series(d / "plot_delay_data.txt"),
            "queue": read_series(d / "plot_queue_data.txt"),
            "settings": settings,
        }
    )


@app.route("/api/runs")
def get_runs() -> Response:
    with hub.cond:
        return jsonify({"runs": list(hub.runs)})


@app.route("/api/network")
def get_network() -> Response:
    """Static road geometry (straight from the SUMO net file) for the live canvas."""
    root = ET.parse(NET_FILE).getroot()  # noqa: S314
    lanes = []
    for edge in root.findall("edge"):
        if edge.get("function") == "internal":
            continue
        for lane in edge.findall("lane"):
            shape = [[float(c) for c in p.split(",")] for p in lane.get("shape", "").split()]
            lanes.append(
                {"id": lane.get("id"), "edge": edge.get("id"), "index": int(lane.get("index", 0)),
                 "width": float(lane.get("width", 3.2)), "shape": shape}
            )
    junction = next(j for j in root.findall("junction") if j.get("id") == TRAFFIC_LIGHT_ID)
    jshape = [[float(c) for c in p.split(",")] for p in junction.get("shape", "").split()]
    lane_links: dict[str, list[int]] = {}
    for c in root.findall("connection"):
        if c.get("tl") == TRAFFIC_LIGHT_ID:
            lane_links.setdefault(f"{c.get('from')}_{c.get('fromLane')}", []).append(int(c.get("linkIndex")))
    return jsonify({"lanes": lanes, "junction": jshape, "lane_links": lane_links, "edge_labels": EDGE_LABEL})


@app.route("/api/start", methods=["POST"])
def start_simulation() -> Response:
    body = request.get_json(silent=True) or {}
    try:
        cfg = clean_config(body)
    except (ValueError, TypeError) as exc:
        return jsonify({"message": str(exc), "status": "error"}), 400

    if not lifecycle_lock.acquire(blocking=False):
        return jsonify({"message": "A start or reset is already in progress", "status": hub.status}), 409
    try:
        # Check and launch under the lifecycle lock: no reset/start can interleave.
        if hub.worker is not None and hub.worker.is_alive():
            return jsonify({"message": "Simulation is already running (or the previous one is still stopping)", "status": hub.status}), 409

        hub.stop_event.clear()
        hub.pause_event.clear()
        hub.speed = float(cfg["speed"])
        hub.reset()
        with hub.cond:
            hub.config = cfg
            hub.status = "starting"
            hub.seq += 1
            hub.cond.notify_all()
        hub.worker = threading.Thread(target=worker, args=(cfg,), daemon=True, name="sumo-worker")
        hub.worker.start()
    finally:
        lifecycle_lock.release()
    return jsonify({"message": "Simulation started", "status": "starting", "config": cfg})


@app.route("/api/stop", methods=["POST"])
def stop_simulation() -> Response:
    hub.stop_event.set()
    hub.pause_event.clear()
    return jsonify({"message": "Stop requested", "status": "stopping"})


@app.route("/api/pause", methods=["POST"])
def pause_simulation() -> Response:
    if hub.status != "running":
        return jsonify({"message": "Not running", "status": hub.status}), 409
    hub.pause_event.set()
    hub.set_status("paused")
    return jsonify({"message": "Paused", "status": "paused"})


@app.route("/api/resume", methods=["POST"])
def resume_simulation() -> Response:
    if hub.status != "paused":
        return jsonify({"message": "Not paused", "status": hub.status}), 409
    hub.pause_event.clear()
    hub.set_status("running")
    return jsonify({"message": "Resumed", "status": "running"})


@app.route("/api/speed", methods=["POST"])
def set_speed() -> Response:
    body = request.get_json(silent=True) or {}
    try:
        speed = float(body.get("speed", 10))
    except (TypeError, ValueError):
        return jsonify({"message": "invalid speed"}), 400
    hub.speed = max(0.0, min(200.0, speed))
    return jsonify({"message": "Speed updated", "speed": hub.speed})


@app.route("/api/reset", methods=["POST"])
def reset_simulation() -> Response:
    if not lifecycle_lock.acquire(blocking=False):
        return jsonify({"message": "A start or reset is already in progress", "status": hub.status}), 409
    try:
        hub.stop_event.set()
        hub.pause_event.clear()  # lets a paused worker see the stop request
        worker_thread = hub.worker
        if worker_thread is not None and worker_thread.is_alive():
            worker_thread.join(timeout=RESET_JOIN_TIMEOUT)
            if worker_thread.is_alive():
                # Keep stop_event set and do NOT reset state: the old worker is still using
                # the shared state and its SUMO connection, and /api/start stays blocked.
                return jsonify({"message": "Previous simulation is still stopping; try again shortly", "status": "stopping"}), 409
        hub.stop_event.clear()
        hub.reset()
    finally:
        lifecycle_lock.release()
    return jsonify({"message": "Reset", "status": "idle"})


@app.route("/api/history")
def history() -> Response:
    with hub.cond:
        return jsonify({"series": hub.series, "decisions": hub.decisions, "runs": hub.runs, **{"run_id": hub.run_id}})


@app.route("/api/stream")
def stream() -> Response:
    """Server-Sent Events: new series points, decisions and the latest snapshot as they happen."""

    def gen():  # noqa: ANN202
        s_cur = d_cur = 0
        seen_seq = -1
        seen_run = hub.run_id
        yield "retry: 1000\n\n"
        while True:
            with hub.cond:
                hub.cond.wait_for(lambda: hub.seq != seen_seq or hub.run_id != seen_run, timeout=15)
                if hub.seq == seen_seq and hub.run_id == seen_run:
                    yield ": keepalive\n\n"
                    continue
                if hub.run_id != seen_run:  # run was reset/restarted -> client must clear charts
                    s_cur = d_cur = 0
                    seen_run = hub.run_id
                    reset_flag = True
                else:
                    reset_flag = False
                seen_seq = hub.seq
                payload = {
                    "reset": reset_flag,
                    "run_id": hub.run_id,
                    "status": hub.status,
                    "error": hub.error,
                    "config": hub.config,
                    "snapshot": hub.snapshot,
                    "series": hub.series[s_cur:],
                    "decisions": hub.decisions[d_cur:],
                    "runs": hub.runs,
                }
                s_cur = len(hub.series)
                d_cur = len(hub.decisions)
            yield f"data: {json.dumps(payload, separators=(',', ':'))}\n\n"
            time.sleep(0.04)  # cap push rate at ~25 Hz

    return Response(gen(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def main() -> None:
    print("Traffic AI dashboard: http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)


if __name__ == "__main__":
    main()
