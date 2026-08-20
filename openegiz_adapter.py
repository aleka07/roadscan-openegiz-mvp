#!/usr/bin/env python3
"""
CLI adapter for exporting or publishing the latest RoadScan MVP result to OpenEgiz.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from server import build_openegiz_payload, read_scans


def main() -> None:
    parser = argparse.ArgumentParser(description="RoadScan MVP -> OpenEgiz payload adapter")
    parser.add_argument("--scan-id", help="Scan id. Defaults to latest scan.")
    parser.add_argument("--out", help="Write payload to a JSON file instead of stdout.")
    args = parser.parse_args()

    scans = read_scans()
    if not scans:
        raise SystemExit("No scans found. Start server.py and run a simulated scan first.")

    scan = scans[0]
    if args.scan_id:
        matches = [item for item in scans if item["id"] == args.scan_id]
        if not matches:
            raise SystemExit(f"Scan not found: {args.scan_id}")
        scan = matches[0]

    payload = {
        "thing_id": scan["thing_id"],
        "mqtt_topic": f"telemetry/{scan['thing_id']}",
        "ditto_message": build_openegiz_payload(scan),
    }

    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(args.out)
    else:
        print(text)


if __name__ == "__main__":
    main()
