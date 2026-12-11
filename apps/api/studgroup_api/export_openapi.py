import argparse
import json
from pathlib import Path

from studgroup_api.main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish deterministic API contract")
    parser.add_argument("--output", type=Path, default=Path("packages/contracts/openapi.json"))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output: Path = args.output
    schema = json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n"
    if args.check:
        if not output.exists() or output.read_text(encoding="utf-8") != schema:
            raise SystemExit("OpenAPI contract is stale; regenerate it from the repository root")
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(schema, encoding="utf-8")


if __name__ == "__main__":
    main()
