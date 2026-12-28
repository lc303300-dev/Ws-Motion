"""Compatibility entry point. The installed code owns the shared contract."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from motionforge.wsdata.contract import Snapshot, ValidationError, parse_snapshot

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path, default=HERE/"example.json")
    parser.add_argument("--schema", action="store_true")
    args = parser.parse_args()
    if args.schema:
        print(json.dumps(Snapshot.model_json_schema(), indent=2))
    else:
        try:
            snap = parse_snapshot(args.file.read_bytes())
        except ValidationError as exc:
            for err in exc.errors(include_input=False, include_url=False):
                print(err["loc"], err["type"], err["msg"])
            raise SystemExit(1)
        except (ValueError, OSError):
            raise SystemExit("Unreadable file, duplicate key or invalid UTF-8 JSON")
        print("OK", snap.schema_version, len(snap.shots), "shots", len(snap.placements), "placements")
