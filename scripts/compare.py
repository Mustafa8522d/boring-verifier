"""Run one trusted unittest tree in a child process and report test identities."""
import ast
import hashlib
import inspect
import json
import sys
import textwrap
import unittest
from pathlib import Path


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def fingerprint(case):
    method = getattr(case, case._testMethodName)
    source = textwrap.dedent(inspect.getsource(method))
    normalized = ast.dump(ast.parse(source))
    return hashlib.sha256(normalized.encode()).hexdigest()


def main():
    sys.path.insert(0, str(Path.cwd()))
    loader = unittest.TestLoader()
    suite = loader.discover(".")
    if loader.errors:
        raise ValueError("\n".join(loader.errors))
    hashes = {}
    for case in cases(suite):
        key = case.id()
        if key in hashes:
            raise ValueError(f"Duplicate test ID: {key}")
        hashes[key] = fingerprint(case)
    if not hashes:
        raise ValueError("No tests discovered")

    passed = []

    class Recorder(unittest.TextTestResult):
        def addSuccess(self, test):
            passed.append(test.id())
            super().addSuccess(test)

    run = unittest.TextTestRunner(resultclass=Recorder).run(suite)
    skipped = [t.id() for t, _ in run.skipped]
    failed = [t.id() for t, _ in run.failures + run.errors]
    other = [t.id() for t, _ in run.expectedFailures] + [t.id() for t in run.unexpectedSuccesses]
    outcomes = passed + skipped + failed + other
    if sorted(outcomes) != sorted(hashes) or run.testsRun != len(hashes):
        raise ValueError("Cannot reconcile results with discovery (fixture error or subtests)")
    print("\nBV_RESULT " + json.dumps(dict(success=run.wasSuccessful(), hashes=hashes, passed=passed, skipped=skipped,
                                         failed=failed, other=other)))
    return int(not run.wasSuccessful())


if __name__ == "__main__":
    sys.exit(main())
