#!/usr/bin/env python3
"""Run the local test suite in parallel, one process per module or chunk (#635).

Each module runs in its own interpreter, so tests never share global state
across modules. A module with more tests than `--chunk` is split into
chunks of test IDs. The report lists the slowest units and the test count;
a unit slower than `--warn-seconds` is named so that one module cannot
silently dominate the suite again.

    python3 scripts/run_tests.py [--jobs N] [--chunk N] [--warn-seconds S] [pattern ...]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"
_RAN = re.compile(r"^Ran (\d+) tests? in", re.MULTILINE)


def _ids(suite) -> list[str]:
    found: list[str] = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            found += _ids(item)
        else:
            found.append(item.id())
    return found


def units(patterns: list[str], chunk: int, modules: list[str] | None = None) -> list[tuple[str, list[str]]]:
    """(label, unittest arguments) for every module, split above `chunk` tests."""
    sys.path.insert(0, str(TESTS))
    sys.path.insert(0, str(ROOT / "scripts"))
    if modules is None:
        modules = sorted(path.stem for path in TESTS.glob("test*.py")
                         if not patterns or any(pattern in path.stem for pattern in patterns))
    result: list[tuple[str, list[str]]] = []
    for module in modules:
        ids = _ids(unittest.defaultTestLoader.loadTestsFromName(module))
        if not ids:
            # A helper such as test_support defines no tests; unittest 3.12+
            # exits 5 ("NO TESTS RAN") for it, which is not a failure.
            continue
        if len(ids) <= chunk:
            result.append((module, [module]))
            continue
        parts = -(-len(ids) // chunk)
        for index in range(parts):
            result.append((f"{module}[{index + 1}/{parts}]", ids[index::parts]))
    return result


def run(label: str, arguments: list[str]) -> tuple[str, int, int, float, str]:
    started = time.monotonic()
    completed = subprocess.run([sys.executable, "-m", "unittest", *arguments], cwd=TESTS,
                               capture_output=True, text=True)
    elapsed = time.monotonic() - started
    output = completed.stdout + completed.stderr
    ran = _RAN.search(output)
    return label, completed.returncode, int(ran.group(1)) if ran else 0, elapsed, output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    parser.add_argument("--chunk", type=int, default=100,
                        help="split a module with more tests than this (default: 100)")
    parser.add_argument("--warn-seconds", type=float, default=120.0,
                        help="name every unit slower than this (default: 120)")
    parser.add_argument("--top", type=int, default=10, help="slowest units to list (default: 10)")
    parser.add_argument("patterns", nargs="*", help="only modules whose name contains one of these")
    options = parser.parse_args(argv)
    planned = units(options.patterns, max(1, options.chunk))
    if not planned:
        print(f"error: no test module matches {' '.join(options.patterns)}", file=sys.stderr)
        return 2
    return run_units(planned, options.jobs, options.warn_seconds, options.top)


def run_units(planned: list[tuple[str, list[str]]], jobs: int, warn_seconds: float = 120.0,
              top: int = 10) -> int:
    """Run planned units `jobs` at a time, print the report; 0 when all pass."""
    started = time.monotonic()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = [pool.submit(run, label, arguments) for label, arguments in planned]
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())
    failed = [result for result in results if result[1] != 0]
    for label, _code, _ran, _elapsed, output in sorted(failed):
        print(f"===== {label} failed =====\n{output}", file=sys.stderr)
    total = sum(result[2] for result in results)
    print(f"{len(planned)} units, {total} tests, {time.monotonic() - started:.1f}s wall, "
          f"{jobs} jobs")
    for label, _code, ran, elapsed, _output in sorted(results, key=lambda r: -r[3])[:top]:
        print(f"  {elapsed:7.1f}s  {ran:4d} tests  {label}")
    slow = [result for result in results if result[3] > warn_seconds]
    for label, _code, _ran, elapsed, _output in slow:
        print(f"warning: {label} took {elapsed:.1f}s, above {warn_seconds:.0f}s", file=sys.stderr)
    if failed:
        print(f"FAILED: {', '.join(sorted(result[0] for result in failed))}", file=sys.stderr)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
