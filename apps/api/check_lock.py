"""Check active lock entries and the complete installed dependency closure."""

import argparse
from importlib.metadata import distribution, distributions
from pathlib import Path

# packaging provides the public PEP 508 parser for this build/CI verifier.
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def locked_versions(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("-r "):
            result.update(locked_versions(path.parent / line[3:]))
            continue
        requirement = Requirement(line)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        specs = list(requirement.specifier)
        if len(specs) != 1 or specs[0].operator != "==" or "*" in specs[0].version:
            raise SystemExit(f"Non-exact lock entry: {requirement.name}")
        name = canonicalize_name(requirement.name)
        if name in result:
            raise SystemExit(f"Duplicate lock entry: {name}")
        result[name] = specs[0].version
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dev", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    lock = locked_versions(root / ("requirements-dev.lock" if args.dev else "requirements.lock"))
    installed: dict[str, str] = {
        canonicalize_name(dist.metadata["Name"]): dist.version
        for dist in distributions()
    }
    # pip is the installer, not an application dependency. Local packages are
    # built from this checkout; verify their dependencies separately below.
    allowed = {"pip", "studgroup-api", "studgroup-worker"}
    for name, version in lock.items():
        if installed.get(name) != version:
            raise SystemExit(f"Locked version mismatch: {name}")
    unexpected = installed.keys() - lock.keys() - allowed
    if unexpected:
        raise SystemExit(f"Unlocked installed packages: {sorted(unexpected)}")

    # pip check verifies ordinary requirements, but not unselected extras.
    # Traverse metadata with requested extras (including psycopg[binary]).
    pending: list[tuple[str, str]] = [("studgroup-api", "dev" if args.dev else ""), ("studgroup-worker", "")]
    visited: set[tuple[str, str]] = set()
    while pending:
        name, extra = pending.pop()
        if (name, extra) in visited:
            continue
        visited.add((name, extra))
        for raw in distribution(name).requires or []:
            req = Requirement(raw)
            if req.marker and not req.marker.evaluate({"extra": extra}):
                continue
            dependency = canonicalize_name(req.name)
            if dependency not in lock and dependency not in {"studgroup-api", "studgroup-worker"}:
                raise SystemExit(f"Missing locked dependency: {dependency}")
            if not req.specifier.contains(installed.get(dependency, ""), prereleases=True):
                raise SystemExit(f"Incompatible locked dependency: {dependency}")
            pending.append((dependency, ""))
            pending.extend((dependency, item) for item in req.extras)
    print(f"Lock verified: {len(lock)} exact package versions")


if __name__ == "__main__":
    main()
