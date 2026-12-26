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


def assigned_names(body):
    """Direct class or module assignments, excluding locals in method bodies."""
    for item in body:
        if isinstance(item, ast.Assign):
            for target in item.targets:
                yield ast.unparse(target)
        elif isinstance(item, ast.AnnAssign) and item.value is not None:
            yield ast.unparse(item.target)


@lru_cache(maxsize=None)
def class_source(cls):
    """Read decorators from the module, including on older Python versions."""
    module = node = module_source(cls.__module__)
    for name in cls.__qualname__.split("."):
        matches = [item for item in node.body if isinstance(item, ast.ClassDef) and item.name == name]
        if len(matches) != 1:
            raise ValueError(f"Ambiguous or dynamic test class: {cls.__qualname__}")
        node = matches[0]
    methods = {}
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            methods.setdefault(item.name, []).append(item)
    prefix = cls.__qualname__ + "."
    assignments = set(assigned_names(node.body))
    assignments.update(target[len(prefix):] for target in assigned_names(module.body)
                       if target.startswith(prefix))
    return [ast.dump(expr) for expr in node.decorator_list], methods, assignments


def fingerprint(case):
    name = case._testMethodName
    bound = getattr(case, name)
    raw = getattr(bound, "__func__", bound)
    method = inspect.unwrap(raw)
    if not inspect.isfunction(method) or method.__closure__ or method.__name__ != name:
        raise ValueError(f"Cannot verify a closure or opaque wrapper: {case.id()}")

    decorators = []
    for cls in type(case).__mro__:
        if cls is object:
            continue
        class_decorators, methods, assignments = class_source(cls)
        decorators.append(class_decorators)
        if raw is not method and name in assignments:
            raise ValueError(f"Cannot verify post-definition wrapper: {case.id()}")
        # Class decorators can install a wrapper for an inherited method.
        # Locate the declaration that owns the unwrapped function.
        if (name in methods and method.__module__ == cls.__module__
                and method.__qualname__ == f"{cls.__qualname__}.{name}"):
            declarations = methods[name]
            break
    else:
        raise ValueError(f"Cannot match runtime method to source: {case.id()}")
    if len(declarations) != 1:
        raise ValueError(f"Ambiguous test declaration: {case.id()}")
    declaration = declarations[0]
    if raw is not method and not declaration.decorator_list and not any(decorators):
        raise ValueError(f"Cannot verify undeclared wrapper: {case.id()}")
    normalized = json.dumps([decorators, ast.dump(declaration)])
    return hashlib.sha256(normalized.encode()).hexdigest()


def main():
    root = Path.cwd()
    script_dir = Path(__file__).resolve().parent
    if not sys.flags.isolated and sys.path and Path(sys.path[0]).resolve() == script_dir:
        sys.path.pop(0)
    sys.path.insert(0, str(root))
    src = root / "src"
    if src.is_dir() and not (src / "__init__.py").exists():
        sys.path.insert(1, str(src))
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
