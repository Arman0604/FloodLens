"""Run the same comparison from a terminal with the demo stopped."""

import argparse
import json

from ..db import DB, migrate
from .archive import history, publish, read_report
from .runner import run, sources


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--regression", action="store_true")
    args = parser.parse_args()
    migrate(DB)
    previous = None
    if args.regression:
        reports = history(DB)
        if not reports:
            raise ValueError("Run the first stress comparison before replaying it.")
        previous = reports[0]
        old = read_report(DB, previous)
        ids = {v["tile"]: v["scene_id"] for v in old["views"]}
        seed = old["seed"]
    else:
        ids = sources(DB)
        seed = 42
    report = run(DB, ids, seed, lambda _: None)
    key = publish(DB, report, previous)
    print(DB.parent / "experiments" / (key + ".json"))
    if previous:
        changed = [
            r
            for r in report["regression"]
            if not (r["mask_identical"] and r["access_identical"] and r["roads_identical"])
        ]
        print(json.dumps(dict(changed=changed, routing=report["routing_replays"]), indent=2))
        if changed or not all(r["reproduced"] for r in report["routing_replays"]):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
