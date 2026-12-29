"""Report packaging prerequisites without invoking build or signing tools."""

import argparse
import json
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    config = json.loads((HERE / "targets.json").read_text(encoding="utf-8"))
    targets = config["targets"]
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--all", action="store_true")
    selection.add_argument("--target", choices=targets)
    parser.add_argument(
        "--dry-run", action="store_true", help="Report missing requirements without failing"
    )
    args = parser.parse_args()

    with (HERE.parents[1] / "pyproject.toml").open("rb") as project:
        version = tomllib.load(project)["project"]["version"]

    plans = []
    for name in targets if args.all else [args.target]:
        target = targets[name]
        filename = f"Kilidown-{version}-{name}.{target['extension']}"
        plans.append(
            {
                "target": name,
                "tools": [target["triple"], *config["tools"], *target["tools"]],
                "files": [
                    filename + suffix for suffix in ("", ".sha256", ".sbom.json", ".manifest.json")
                ],
                "missing": config["missing"] + target["missing"],
            }
        )
    print(json.dumps(plans, indent=2))
    return int(not args.dry_run and any(plan["missing"] for plan in plans))


if __name__ == "__main__":
    raise SystemExit(main())
