"""Run one trusted unittest tree in a child process and report test identities."""
import ast
from functools import lru_cache
import hashlib
import inspect
import json
import sys
import unittest
from pathlib import Path


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


@lru_cache(maxsize=None)
def module_source(name):
    return ast.parse(inspect.getsource(sys.modules[name]))


@lru_cache(maxsize=None)
def class_source(cls):
    """Read decorators from the module, including on older Python versions."""
    node = module_source(cls.__module__)
    for name in cls.__qualname__.split("."):
        matches = [item for item in node.body if isinstance(item, ast.ClassDef) and item.name == name]
        if len(matches) != 1:
            raise ValueError(f"Ambiguous or dynamic test class: {cls.__qualname__}")
        node = matches[0]
    methods = {}
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            methods.setdefault(item.name, []).append(item)
    return [ast.dump(expr) for expr in node.decorator_list], methods


def fingerprint(case):
    name = case._testMethodName
    bound = getattr(case, name)
    method = inspect.unwrap(getattr(bound, "__func__", bound))
    if not inspect.isfunction(method) or method.__closure__ or method.__name__ != name:
        raise ValueError(f"Cannot verify a closure or opaque wrapper: {case.id()}")

    decorators = []
    for cls in type(case).__mro__:
        class_decorators, methods = class_source(cls)
        decorators.append(class_decorators)
        if name in vars(cls):
            break
    declarations = methods.get(name, [])
    if (len(declarations) != 1 or method.__module__ != cls.__module__
            or method.__qualname__ != f"{cls.__qualname__}.{name}"):
        raise ValueError(f"Cannot match runtime method to source: {case.id()}")
    normalized = json.dumps([decorators, ast.dump(declarations[0])])
    return hashlib.sha256(normalized.encode()).hexdigest()


def main():
    root = Path.cwd()
    sys.path.insert(0, str(root))
    if (root / "src").is_dir():
        sys.path.insert(1, str(root / "src"))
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
    subtest_parents = {}

    class Recorder(unittest.TextTestResult):
        def addSubTest(self, test, subtest, err):
            if err is not None:
                subtest_parents[subtest] = test.id()
            super().addSubTest(test, subtest, err)

        def addSkip(self, test, reason):
            if isinstance(getattr(test, "test_case", None), unittest.TestCase):
                subtest_parents[test] = test.test_case.id()
            super().addSkip(test, reason)

        def addSuccess(self, test):
            passed.append(test.id())
            super().addSuccess(test)

    run = unittest.TextTestRunner(resultclass=Recorder).run(suite)

    # Reconcile at method granularity. A failure takes precedence over a skip.
    def parents(entries):
        return {subtest_parents.get(t, t.id()) for t, _ in entries}

    failures = parents(run.failures + run.errors)
    failed = sorted(failures)
    skipped = sorted(parents(run.skipped) - failures)
    other = [t.id() for t, _ in run.expectedFailures] + [t.id() for t in run.unexpectedSuccesses]
    outcomes = passed + skipped + failed + other
    if sorted(outcomes) != sorted(hashes) or run.testsRun != len(hashes):
        raise ValueError("Cannot reconcile results with discovery (fixture error or ambiguous outcomes)")
    print("\nBV_RESULT " + json.dumps(dict(success=run.wasSuccessful(), hashes=hashes, passed=passed, skipped=skipped,
                                         failed=failed, other=other)))
    return int(not run.wasSuccessful())


if __name__ == "__main__":
    sys.exit(main())
