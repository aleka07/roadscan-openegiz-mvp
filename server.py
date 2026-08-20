#!/usr/bin/env python3
"""
RoadScan MVP local server.

The app is intentionally dependency-light: it serves a small web UI, generates a
repeatable road-scan demo, stores scan results as JSON, and produces an
OpenEgiz/Eclipse Ditto-compatible feature update payload.
"""

from __future__ import annotations

import json
import mimetypes
import random
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from model.crack_detector import REAL_RUN_FILE, run_batch


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATA_DIR = ROOT / "data"
SCANS_FILE = DATA_DIR / "scans.json"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_THING_ID = "org.openegiz:road-scan-mvp"


ROUTE_POINTS = [
    {"lat": 43.2382, "lon": 76.8893, "label": "Абая / Саина"},
    {"lat": 43.2387, "lon": 76.9026, "label": "Абая / Момышулы"},
    {"lat": 43.2391, "lon": 76.9164, "label": "Абая / Алтынсарина"},
    {"lat": 43.2397, "lon": 76.9315, "label": "Абая / Гагарина"},
    {"lat": 43.2405, "lon": 76.9463, "label": "Абая / Байтурсынова"},
    {"lat": 43.2410, "lon": 76.9619, "label": "Абая / Достык"},
    {"lat": 43.2416, "lon": 76.9768, "label": "Абая / Калдаякова"},
]

DEFECT_TYPES = [
    ("crack", "трещина"),
    ("pothole", "выбоина"),
    ("rutting", "колейность"),
    ("patch", "заплатка"),
]


@dataclass
class Defect:
    id: str
    type: str
    label: str
    severity: float
    confidence: float
    lat: float
    lon: float
    frame_id: str
    segment: str


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_store() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not SCANS_FILE.exists():
        SCANS_FILE.write_text("[]\n", encoding="utf-8")


def read_scans() -> list[dict[str, Any]]:
    ensure_store()
    try:
        return json.loads(SCANS_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


def write_scans(scans: list[dict[str, Any]]) -> None:
    ensure_store()
    SCANS_FILE.write_text(
        json.dumps(scans, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def severity_bucket(value: float) -> str:
    if value >= 0.74:
        return "high"
    if value >= 0.46:
        return "medium"
    return "low"


def interpolate(a: float, b: float, factor: float) -> float:
    return a + (b - a) * factor


def create_simulated_scan(route_id: str = "abay-demo", scanner_id: str = "roadscan-unit-01") -> dict[str, Any]:
    timestamp = now_iso()
    seed = int(time.time() // 30)
    rng = random.Random(seed)

    frames: list[dict[str, Any]] = []
    defects: list[Defect] = []
    distance_km = 0.0

    for index in range(len(ROUTE_POINTS) - 1):
        start = ROUTE_POINTS[index]
        end = ROUTE_POINTS[index + 1]
        segment_id = f"seg-{index + 1:02d}"
        segment_distance = 0.42 + rng.random() * 0.21
        distance_km += segment_distance

        frame_id = f"frame-{index + 1:03d}"
        frame_lat = round(interpolate(start["lat"], end["lat"], 0.55), 6)
        frame_lon = round(interpolate(start["lon"], end["lon"], 0.55), 6)
        frame_defect_count = rng.choice([0, 1, 1, 2, 2, 3])

        frames.append(
            {
                "id": frame_id,
                "segment": segment_id,
                "lat": frame_lat,
                "lon": frame_lon,
                "image_ref": f"demo://{route_id}/{frame_id}.jpg",
                "captured_at": timestamp,
                "quality": round(rng.uniform(0.72, 0.94), 2),
            }
        )

        for local_index in range(frame_defect_count):
            defect_type, label = rng.choice(DEFECT_TYPES)
            severity = round(rng.uniform(0.18, 0.92), 2)
            defect_lat = round(frame_lat + rng.uniform(-0.00045, 0.00045), 6)
            defect_lon = round(frame_lon + rng.uniform(-0.00075, 0.00075), 6)
            defect_id = f"d-{index + 1:02d}-{local_index + 1:02d}"
            defects.append(
                Defect(
                    id=defect_id,
                    type=defect_type,
                    label=label,
                    severity=severity,
                    confidence=round(rng.uniform(0.55, 0.89), 2),
                    lat=defect_lat,
                    lon=defect_lon,
                    frame_id=frame_id,
                    segment=segment_id,
                )
            )

    defect_dicts = [asdict(item) for item in defects]
    high = sum(1 for item in defects if severity_bucket(item.severity) == "high")
    medium = sum(1 for item in defects if severity_bucket(item.severity) == "medium")
    weighted_damage = sum(item.severity for item in defects)
    condition_score = max(0, round(100 - weighted_damage * 5.8, 1))

    segment_summary = []
    for index in range(len(ROUTE_POINTS) - 1):
        segment_id = f"seg-{index + 1:02d}"
        segment_defects = [item for item in defects if item.segment == segment_id]
        segment_damage = sum(item.severity for item in segment_defects)
        segment_summary.append(
            {
                "id": segment_id,
                "from": ROUTE_POINTS[index]["label"],
                "to": ROUTE_POINTS[index + 1]["label"],
                "defects": len(segment_defects),
                "priority": "high"
                if any(item.severity >= 0.74 for item in segment_defects)
                else "medium"
                if segment_damage >= 0.75
                else "low",
                "condition_score": max(0, round(100 - segment_damage * 12.5, 1)),
            }
        )

    scan = {
        "id": f"scan-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "route_id": route_id,
        "scanner_id": scanner_id,
        "thing_id": DEFAULT_THING_ID,
        "status": "processed",
        "created_at": timestamp,
        "distance_km": round(distance_km, 2),
        "frames_total": len(frames),
        "frames": frames,
        "route": ROUTE_POINTS,
        "defects": defect_dicts,
        "segments": segment_summary,
        "summary": {
            "defects_total": len(defects),
            "high_priority": high,
            "medium_priority": medium,
            "condition_score": condition_score,
            "manual_review_required": high + medium,
            "mvp_note": "Demo detector output. Production accuracy is outside MVP scope.",
        },
    }

    scans = read_scans()
    scans.insert(0, scan)
    write_scans(scans[:20])
    return scan


def feature(value: Any, timestamp: str | None = None) -> dict[str, Any]:
    return {
        "properties": {
            "value": value,
            "timestamp": timestamp or now_iso(),
        }
    }


def build_openegiz_payload(scan: dict[str, Any]) -> dict[str, Any]:
    thing_id = scan.get("thing_id") or DEFAULT_THING_ID
    namespace, name = thing_id.split(":", 1)
    timestamp = now_iso()

    features = {
        "road_scanner_state": feature(
            {
                "scanner_id": scan["scanner_id"],
                "status": scan["status"],
                "route_id": scan["route_id"],
                "last_scan_id": scan["id"],
                "last_scan_at": scan["created_at"],
            },
            timestamp,
        ),
        "road_scan_summary": feature(
            {
                **scan["summary"],
                "scan_id": scan["id"],
                "distance_km": scan["distance_km"],
                "frames_total": scan["frames_total"],
            },
            timestamp,
        ),
        "road_defects": feature(scan["defects"], timestamp),
        "road_segments": feature(scan["segments"], timestamp),
    }

    return {
        "topic": f"{namespace}/{name}/things/twin/commands/merge",
        "headers": {
            "content-type": "application/merge-patch+json",
        },
        "path": "/features",
        "value": features,
    }


def latest_scan() -> dict[str, Any] | None:
    scans = read_scans()
    return scans[0] if scans else None


def read_real_run() -> dict[str, Any] | None:
    if not REAL_RUN_FILE.exists():
        return None
    try:
        return json.loads(REAL_RUN_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def real_run_to_scan(run: dict[str, Any]) -> dict[str, Any]:
    timestamp = now_iso()
    defects = []
    frames = []
    route = ROUTE_POINTS

    for sample_index, sample in enumerate(run.get("samples", [])):
        route_point = route[min(sample_index, len(route) - 1)]
        next_point = route[min(sample_index + 1, len(route) - 1)]
        lat = round(interpolate(route_point["lat"], next_point["lat"], 0.42), 6)
        lon = round(interpolate(route_point["lon"], next_point["lon"], 0.42), 6)
        frame_id = f"real-frame-{sample.get('id', sample_index + 1)}"
        frames.append(
            {
                "id": frame_id,
                "segment": f"seg-{sample_index + 1:02d}",
                "lat": lat,
                "lon": lon,
                "image_ref": sample.get("image_url"),
                "annotated_ref": sample.get("annotated_url"),
                "captured_at": sample.get("summary", {}).get("inferred_at") or timestamp,
                "quality": 1.0,
                "source_dataset": sample.get("source_dataset"),
            }
        )

        for detection_index, detection in enumerate(sample.get("detections", []), 1):
            offset = (detection_index - 1) * 0.000035
            defects.append(
                {
                    "id": f"{sample.get('id')}-{detection.get('id')}",
                    "type": "crack",
                    "label": "трещина",
                    "severity": detection.get("severity", 0),
                    "confidence": detection.get("confidence", 0),
                    "lat": round(lat + offset, 6),
                    "lon": round(lon + offset, 6),
                    "frame_id": frame_id,
                    "segment": f"seg-{sample_index + 1:02d}",
                    "bbox": detection.get("bbox"),
                    "area_px": detection.get("area_px"),
                    "length_px": detection.get("length_px"),
                    "annotated_ref": sample.get("annotated_url"),
                    "source_sample": sample.get("id"),
                }
            )

    high = sum(1 for item in defects if severity_bucket(float(item.get("severity") or 0)) == "high")
    medium = sum(1 for item in defects if severity_bucket(float(item.get("severity") or 0)) == "medium")
    weighted_damage = sum(float(item.get("severity") or 0) for item in defects)
    condition_score = max(0, round(100 - weighted_damage * 1.05, 1))

    segment_summary = []
    for index, frame in enumerate(frames):
        segment_defects = [item for item in defects if item["segment"] == frame["segment"]]
        damage = sum(float(item.get("severity") or 0) for item in segment_defects)
        segment_summary.append(
            {
                "id": frame["segment"],
                "from": route[min(index, len(route) - 1)]["label"],
                "to": route[min(index + 1, len(route) - 1)]["label"],
                "defects": len(segment_defects),
                "priority": "high"
                if any(float(item.get("severity") or 0) >= 0.74 for item in segment_defects)
                else "medium"
                if damage >= 2.0
                else "low",
                "condition_score": max(0, round(100 - damage * 4.2, 1)),
            }
        )

    scan = {
        "id": f"real-scan-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "route_id": "crackforest-real-samples",
        "scanner_id": "roadscan-mvp-real-baseline",
        "thing_id": DEFAULT_THING_ID,
        "status": "processed",
        "mode": "real_model",
        "created_at": timestamp,
        "distance_km": round(max(0.5, len(frames) * 0.47), 2),
        "frames_total": len(frames),
        "frames": frames,
        "route": route[: max(2, min(len(route), len(frames) + 1))],
        "defects": defects,
        "segments": segment_summary,
        "summary": {
            "defects_total": len(defects),
            "high_priority": high,
            "medium_priority": medium,
            "condition_score": condition_score,
            "manual_review_required": high + medium,
            "real_data": True,
            "dataset": "CrackForest Dataset",
            "model_name": "RoadScan Crack Baseline v1",
            "mean_precision": run.get("aggregate", {}).get("mean_precision"),
            "mean_recall": run.get("aggregate", {}).get("mean_recall"),
            "mean_f1": run.get("aggregate", {}).get("mean_f1"),
            "mean_iou": run.get("aggregate", {}).get("mean_iou"),
            "mvp_note": "Real CrackForest images, local baseline detector, ground truth used only for evaluation.",
        },
        "real_inference": run,
    }

    scans = read_scans()
    scans.insert(0, scan)
    write_scans(scans[:20])
    return scan


class RoadScanHandler(BaseHTTPRequestHandler):
    server_version = "RoadScanMVP/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            return {}

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/status":
            self.send_json(
                {
                    "ok": True,
                    "service": "roadscan-mvp",
                    "openegiz_thing_id": DEFAULT_THING_ID,
                    "scans": len(read_scans()),
                }
            )
            return

        if path == "/api/scans":
            self.send_json({"scans": read_scans()})
            return

        if path == "/api/real/latest":
            run = read_real_run()
            self.send_json({"run": run})
            return

        if path == "/api/openegiz/payload":
            params = parse_qs(parsed.query)
            scan = self.find_scan(params.get("scan_id", [None])[0])
            if not scan:
                self.send_json({"error": "No scan found. Run a simulation first."}, 404)
                return
            self.send_json({"thing_id": scan["thing_id"], "payload": build_openegiz_payload(scan)})
            return

        self.serve_static(path)

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        self.serve_static(parsed.path, head_only=True)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        body = self.read_json()

        if path == "/api/scans/simulate":
            scan = create_simulated_scan(
                route_id=body.get("route_id") or "abay-demo",
                scanner_id=body.get("scanner_id") or "roadscan-unit-01",
            )
            self.send_json({"scan": scan}, 201)
            return

        if path == "/api/real/run":
            run = run_batch()
            self.send_json({"run": run}, 201)
            return

        if path == "/api/real/scan":
            run = run_batch()
            scan = real_run_to_scan(run)
            self.send_json({"scan": scan, "run": run}, 201)
            return

        if path == "/api/scans/reset":
            write_scans([])
            self.send_json({"ok": True, "scans": []})
            return

        if path == "/api/openegiz/payload":
            scan = self.find_scan(body.get("scan_id"))
            if not scan:
                self.send_json({"error": "No scan found. Run a simulation first."}, 404)
                return
            self.send_json({"thing_id": scan["thing_id"], "payload": build_openegiz_payload(scan)})
            return

        if path == "/api/openegiz/publish":
            scan = self.find_scan(body.get("scan_id"))
            if not scan:
                self.send_json({"error": "No scan found. Run a simulation first."}, 404)
                return
            result, status = self.publish_to_openegiz(scan, body)
            self.send_json(result, status)
            return

        self.send_json({"error": "Unknown endpoint"}, 404)

    def find_scan(self, scan_id: str | None) -> dict[str, Any] | None:
        scans = read_scans()
        if not scans:
            return None
        if not scan_id:
            return scans[0]
        return next((scan for scan in scans if scan["id"] == scan_id), None)

    def publish_to_openegiz(self, scan: dict[str, Any], options: dict[str, Any]) -> tuple[dict[str, Any], int]:
        payload = build_openegiz_payload(scan)
        host = options.get("mqtt_host") or "localhost"
        port = int(options.get("mqtt_port") or 30511)
        topic = f"telemetry/{scan['thing_id']}"

        try:
            import paho.mqtt.client as mqtt  # type: ignore
        except Exception:
            return (
                {
                    "published": False,
                    "reason": "paho-mqtt is not installed. Use the payload export or install requirements.txt.",
                    "topic": topic,
                    "payload": payload,
                },
                503,
            )

        try:
            client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2,
                client_id=f"roadscan-mvp-{random.randint(1000, 9999)}",
                protocol=mqtt.MQTTv5,
            )
            client.connect(host, port, keepalive=60)
            client.loop_start()
            result = client.publish(topic, json.dumps(payload), qos=0)
            result.wait_for_publish(timeout=5)
            client.loop_stop()
            client.disconnect()
        except Exception as exc:
            return (
                {
                    "published": False,
                    "reason": str(exc),
                    "topic": topic,
                    "payload": payload,
                },
                502,
            )

        return {"published": True, "topic": topic, "payload": payload}, 200

    def serve_static(self, path: str, head_only: bool = False) -> None:
        if path in {"", "/"}:
            file_path = STATIC_DIR / "index.html"
        elif path.startswith("/static/"):
            file_path = STATIC_DIR / path.removeprefix("/static/")
        elif path.startswith("/data/"):
            file_path = ROOT / path.lstrip("/")
        else:
            file_path = STATIC_DIR / path.lstrip("/")

        try:
            resolved = file_path.resolve()
            if path.startswith("/data/"):
                resolved.relative_to(DATA_DIR.resolve())
            else:
                resolved.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self.send_error(403)
            return

        if not resolved.exists() or not resolved.is_file():
            self.send_error(404)
            return

        content_type = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        body = resolved.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head_only:
            self.wfile.write(body)


class RoadScanHTTPServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)


def main() -> None:
    host = DEFAULT_HOST
    port = DEFAULT_PORT

    if len(sys.argv) >= 2:
        port = int(sys.argv[1])
    if len(sys.argv) >= 3:
        host = sys.argv[2]

    ensure_store()
    server = RoadScanHTTPServer((host, port), RoadScanHandler)
    print(f"RoadScan MVP: http://{host}:{port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping RoadScan MVP.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
