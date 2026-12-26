"""Run with python -B -m unittest -v test_verify from the repository root."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import verify


class SummaryTests(unittest.TestCase):
    NODE_TAP = (
        "TAP version 13\nok 1 - totals\nok 2 - export\n1..2\n"
        "# tests 2\n# suites 0\n# pass 2\n# fail 0\n"
        "# cancelled 0\n# skipped 0\n# todo 0\n"
    )

    def test_node_accepts_clean_tap(self):
        self.assertEqual(verify.parse_summary("node", self.NODE_TAP, ""), 2)

    def test_node_crlf(self):
        tap = self.NODE_TAP.replace("\n", "\r\n")
        self.assertEqual(verify.parse_summary("node", tap, ""), 2)
        self.assertIsNone(verify.parse_summary("node", tap.replace("# skipped 0", "# skipped 1"), ""))

    def test_node_rejects_skipped_tap(self):
        skipped = self.NODE_TAP.replace("ok 2 - export", "ok 2 - export # SKIP")
        skipped = skipped.replace("# pass 2", "# pass 1").replace("# skipped 0", "# skipped 1")
        self.assertIsNone(verify.parse_summary("node", skipped, ""))

    def test_node_rejects_not_ok_even_with_clean_counts(self):
        conflicting = self.NODE_TAP.replace("ok 2 - export", "not ok 2 - export")
        self.assertIsNone(verify.parse_summary("node", conflicting, ""))

    def test_pytest_ignores_log_text_and_warnings(self):
        out = "2 failed login attempts\nUserWarning: 0 errors\n=== 3 passed, 1 warning in 0.02s ===\n"
        self.assertEqual(verify.parse_summary("pytest", out, "1 skipped payment"), 3)

    def test_pytest_rejects_incomplete_results(self):
        for extra in ("skipped", "xfailed", "xpassed", "deselected", "failed", "error", "rerun"):
            with self.subTest(extra=extra):
                out = f"3 passed, 1 {extra} in 0.01s"
                self.assertIsNone(verify.parse_summary("pytest", out, ""))

    def test_unittest_requires_plain_ok(self):
        report = "Ran 3 tests in 0.01s\n\nOK"
        self.assertEqual(verify.parse_summary("unittest", "", report), 3)
        for suffix in (" (skipped=1)", " (expected failures=1)"):
            self.assertIsNone(verify.parse_summary("unittest", "", report + suffix))


class SignalTests(unittest.TestCase):
    def test_rust_inline_assertions(self):
        code = b"assert!(ok);\nassert_eq!(a, b);\nassert_ne!(i, j);\nassertion!(x);"
        for side, old, new in (("current", None, code), ("base", code, b"")):
            with self.subTest(side=side):
                flags = verify.signals("src/lib.rs", old, new)
                self.assertEqual([(f["side"], f["line"]) for f in flags],
                                 [(side, 1), (side, 2), (side, 3)])

    def test_unfinished_markers_are_case_sensitive(self):
        self.assertEqual(verify.signals("app.py", None, b"def save(todo): return todo"), [])
        flags = verify.signals("app.py", None, b"# TODO\n# FIXME\nraise NotImplementedError")
        self.assertEqual([f["line"] for f in flags if f["reason"] == "unfinished work"], [1, 2, 3])

    def test_common_words_outside_tests(self):
        source = b"const verify = require('verify');\n// should expect a response"
        self.assertEqual(verify.signals("app.js", source, source + b"\nverify()"), [])
        self.assertEqual(verify.signals("app.js", source, b""), [])
        self.assertTrue(verify.signals("app.py", b"assert value", b""))
        self.assertEqual(verify.signals("app.py", None, b"assertion.search(line)\nassertions = []"), [])
        self.assertEqual(verify.signals("app.py", None, b"return {x.id() for x in cases}"), [])
        self.assertTrue(verify.signals("app.test.js", b"expect(x).toBe(1)", b""))

    def test_fractional_returns(self):
        data = b"return 0.5\nreturn -0.25\nreturn 0\nreturn 0.0\nreturn +0.0010\n"
        self.assertEqual([f["line"] for f in verify.signals("a.py", None, data)], [1, 2, 5])

    def test_multiline_catch(self):
        flags = verify.signals("app.js", b"catch (e) {\n    throw e;\n}", b"catch (e) {\n\n}")
        self.assertEqual([(f["reason"], f["line"]) for f in flags], [("suppressed error", 1)])

    def test_docs_do_not_trigger_code_reviews(self):
        self.assertEqual(verify.signals("README.md", None, b"require a placeholder"), [])

    def test_crlf_does_not_flag_unchanged_lines(self):
        before = b'version = "1"\ntestpaths = ["tests"]\n'
        after = before.replace(b"\n", b"\r\n")
        self.assertEqual(verify.signals("pyproject.toml", before, after), [])
        bumped = after.replace(b'"1"', b'"2"')
        self.assertEqual(verify.signals("pyproject.toml", before, bumped), [])

    def test_crlf_preserves_real_findings_and_line_numbers(self):
        before = b"def total(price, units):\n    return price * units\n"
        after = b"def total(price, units):\r\n    return 30\r\n"
        flags = verify.signals("billing.py", before, after)
        self.assertEqual([f["line"] for f in flags if "literal return" in f["reason"]], [2])

    def test_ordinary_code_and_guard_returns(self):
        code = b"def value(disabled, ignore, exclude):\n    if disabled: return False\n    if ignore: return None\n    return 0\n"
        for path in ("app/options.py", "src/contest.py"):
            with self.subTest(path=path):
                self.assertEqual(verify.signals(path, None, code), [])

    def test_nontrivial_constant_still_flagged(self):
        flags = verify.signals("billing.py", None, b"def total(price, units):\n    return 30\n")
        self.assertTrue(any(f["line"] == 2 and "literal return" in f["reason"] for f in flags))

    def test_test_and_config_paths(self):
        for path, line, reason in [
            ("src/view.spec.ts", b"it.only('case', fn)", "skip or focus"),
            ("tests/check.py", b"@unittest.skip('later')", "skip or focus"),
            ("test upload.js", b"test.skip('case', fn)", "skip or focus"),
            ("pyproject.toml", b"addopts = '-k small'", "test selection"),
            ("pytest.ini", b"testpaths = unit", "test selection"),
            ("web/jest.config.ts", b"testMatch: []", "test selection"),
        ]:
            with self.subTest(path=path):
                self.assertIn(reason, [x["reason"] for x in verify.signals(path, None, line)])

    def test_empty_handlers_with_unchanged_header(self):
        header = b"try:\n    run()\nexcept Exception:\n"
        for body in (b"    ...", b"    # intentional\n\n    pass", b"    # comment\n    ..."):
            with self.subTest(body=body):
                flags = verify.signals("app.py", header + b"    raise", header + body)
                self.assertEqual([f["line"] for f in flags if f["reason"] == "suppressed error"], [3])

    def test_unrelated_edit_does_not_flag_old_handler(self):
        before = b"try:\n    run()\nexcept Exception:\n    pass\n"
        self.assertEqual(verify.signals("app.py", before, before + b"done()\n"), [])

    def test_handler_with_real_action_is_not_empty(self):
        code = b"try:\n    run()\nexcept Exception:\n    pass\n    raise\n"
        self.assertEqual(verify.signals("app.py", None, code), [])


class CommandTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def invoke(self, *args, env=None):
        p = subprocess.run([sys.executable, "-I", "-B", verify.__file__, "--root", self.root, *args],
                           capture_output=True, text=True, timeout=30, env=env)
        self.assertTrue(p.stdout, p.stderr)
        return p.returncode, json.loads(p.stdout)

    def baseline(self):
        (self.root / "old.py").write_bytes(b"legacy = 1\n")
        for args in (["init"], ["add", "old.py"], ["-c", "user.name=Fixture", "-c",
                     "user.email=fixture@example.invalid", "commit", "--no-gpg-sign", "-m", "base"]):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def compare_modules(self, old, new, *options, env=None):
        for name, source in (("before", old), ("after", new)):
            folder = self.root / name
            folder.mkdir(exist_ok=True)
            (folder / "test_demo.py").write_text(source)
        return self.invoke("--root", str(self.root / "after"), "compare", "--before",
                           str(self.root / "before"), *options, env=env)

    def compare_cases(self, old, new, *options, env=None):
        header = "import unittest\nclass T(unittest.TestCase):\n"
        return self.compare_modules(header + old, header + new, *options, env=env)

    def test_src_package_keeps_stdlib_imports(self):
        for name in ("before", "after"):
            src = self.root / name / "src"
            src.mkdir(parents=True)
            (src / "__init__.py").write_text("")
            (src / "logging.py").write_text("LOCAL = 42\n")
        test = """    def test_import(self):
        from importlib.machinery import PathFinder
        from src import logging as local
        self.assertEqual(local.LOCAL, 42)
        self.assertNotEqual(PathFinder.find_spec('logging').origin, local.__file__)
"""
        code, report = self.compare_cases(test, test)
        self.assertEqual((code, report["verdict"]), (0, "PROVED"))

    def test_inherited_pythonpath_precedes_verifier_scripts(self):
        (self.root / "verify.py").write_text("FROM_PROJECT = True\n")
        method = "    def test_import(self):\n        import verify\n        self.assertTrue(verify.FROM_PROJECT)\n"
        env = {**os.environ, "PYTHONPATH": str(self.root)}
        code, report = self.compare_cases(method, method, "--inherit-python-env", env=env)
        self.assertEqual((code, report["verdict"]), (0, "PROVED"))

    def test_post_definition_patch(self):
        original = """import unittest
from unittest.mock import patch
def price(): return 99
class T(unittest.TestCase):
    def test_x(self): self.assertEqual(price(), 42)
"""
        for assignment in ('    test_x = patch("test_demo.price", new=lambda: 42)(test_x)',
                           'T.test_x = patch("test_demo.price", new=lambda: 42)(T.test_x)'):
            with self.subTest(assignment=assignment):
                code, report = self.compare_modules(original, original + assignment + "\n")
                self.assertEqual(report["before"]["failed"], ["test_demo.T.test_x"])
                self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))
                self.assertIn("wrapper", report["reason"])
                self.assertTrue(report["reason"].isascii())

    def test_patch_after_existing_decorator(self):
        old = """import unittest
from unittest.mock import patch
def price(): return 99
class T(unittest.TestCase):
    @unittest.skipIf(False, "enabled")
    def test_x(self): self.assertEqual(price(), 42)
"""
        new = old + 'T.test_x = patch("test_demo.price", new=lambda: 42)(T.test_x)\n'
        code, report = self.compare_modules(old, new)
        self.assertEqual(code, 1)
        self.assertIn("post-definition wrapper", report["reason"])

    def test_indirect_wrapper_without_decorator(self):
        old = """import unittest
from unittest.mock import patch
def price(): return 99
class T(unittest.TestCase):
    def test_x(self): self.assertEqual(price(), 42)
"""
        new = old + 'setattr(T, "test_x", patch("test_demo.price", new=lambda: 42)(T.test_x))\n'
        code, report = self.compare_modules(old, new)
        self.assertEqual(code, 1)
        self.assertIn("undeclared wrapper", report["reason"])

    def test_inherited_class_patch(self):
        test = """import unittest
from unittest.mock import patch
def price(): return 99
class Base:
    def test_x(self): self.assertEqual(price(), 42)
@patch("test_demo.price", new=lambda: 42)
class T(Base, unittest.TestCase): pass
"""
        code, report = self.compare_modules(test, test)
        self.assertEqual((code, report["verdict"]), (0, "PROVED"))
        code, report = self.compare_modules(test.replace("lambda: 42", "lambda: 99"), test)
        self.assertEqual((code, report["changed"]), (1, ["test_demo.T.test_x"]))

    def test_non_wrapping_decorator(self):
        old = """import unittest
def decorate(fn):
    def wrapper(self):
        return fn(self)
    return wrapper
class T(unittest.TestCase):
    @decorate
    def test_x(self): self.assertEqual(42, 99)
"""
        code, report = self.compare_modules(old, old.replace("99", "42"))
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))
        self.assertIn("opaque wrapper", report["before"]["stderr_tail"])

    def test_wrapped_method_checks_original_source(self):
        old = """import unittest
from functools import wraps
def decorate(fn):
    @wraps(fn)
    def wrapper(self):
        return fn(self)
    return wrapper
class T(unittest.TestCase):
    @decorate
    def test_x(self): self.assertEqual(42, 99)
"""
        code, report = self.compare_modules(old, old.replace("99", "42"))
        self.assertEqual((code, report["changed"]), (1, ["test_demo.T.test_x"]))

    def test_class_patch(self):
        old = """import unittest
from unittest.mock import patch
def price(): return 42
@patch("test_demo.price", return_value=99)
class T(unittest.TestCase):
    def test_x(self, mock_price): self.assertEqual(price(), 42)
"""
        code, report = self.compare_modules(old, old.replace("99", "42"))
        self.assertEqual(code, 1)
        self.assertEqual(report["changed"], ["test_demo.T.test_x"])

    def test_factory_closure(self):
        old = """import unittest
class T(unittest.TestCase): pass
def make(value):
    def test_one(self): self.assertEqual(value, 42)
    return test_one
T.test_one = make(99)
"""
        code, report = self.compare_modules(old, old.replace("99", "42"))
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))
        self.assertIn("closure", report["before"]["stderr_tail"])

    def test_alias_is_not_a_method_declaration(self):
        test = "    def helper(self): pass\n    test_alias = helper\n"
        code, report = self.compare_cases(test, test)
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))

    def test_foreign_method_reports_source_mismatch(self):
        source = """import unittest
class Other:
    def test_x(self): pass
class T(unittest.TestCase):
    test_x = Other.test_x
"""
        code, report = self.compare_modules(source, source)
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))
        self.assertIn("Cannot match runtime method to source: test_demo.T.test_x", report["reason"])
        self.assertNotIn("TypeError", report["before"]["stderr_tail"])

    def test_skipped_subtest_is_not_a_pass(self):
        test = "    def test_x(self):\n        with self.subTest(x=3): self.skipTest('later')\n"
        code, report = self.compare_cases(test, test)
        self.assertEqual((code, report["after"]["skipped"]), (1, ["test_demo.T.test_x"]))

    def test_fixed_subtests_and_snapshot_src(self):
        test = """import unittest
from calc import double
class T(unittest.TestCase):
    def test_x(self):
        for x in (2, 3, 4):
            with self.subTest(x=x):
                self.assertEqual(double(x), 2*x)
"""
        for folder, expr in (("before", "x"), ("after", "2*x")):
            src = self.root / folder / "src"
            src.mkdir(parents=True)
            (src / "calc.py").write_text(f"def double(x): return {expr}\n")
        code, report = self.compare_modules(test, test)
        self.assertEqual((code, report["verdict"]), (0, "PROVED"))
        self.assertEqual(report["before"]["failed"], ["test_demo.T.test_x"])
        self.assertEqual(report["after"]["passed"], 1)

    def test_subtest_failure_still_present(self):
        method = "    def test_x(self):\n        with self.subTest(x=3): self.fail()\n"
        code, report = self.compare_cases(method, method)
        self.assertEqual(code, 1)
        self.assertEqual(report["after"]["failed"], ["test_demo.T.test_x"])

    def test_compare_interpreter(self):
        method = "    def test_ok(self): pass\n"
        code, report = self.compare_cases(method, method, "--python", sys.executable)
        self.assertEqual((code, report["argv"][0]), (0, sys.executable))
        code, report = self.compare_cases(method, method, "--python", "missing/python")
        self.assertEqual(code, 1)
        self.assertIn("not found", report["reason"])

    def test_compare_import_environment_is_opt_in(self):
        (self.root / "bv_external_fixture.py").write_text("VALUE = 42\n")
        method = ("    def test_env(self):\n        from bv_external_fixture import VALUE\n"
                  "        self.assertEqual(VALUE, 42)\n")
        env = {**os.environ, "PYTHONPATH": str(self.root)}
        self.assertEqual(self.compare_cases(method, method, env=env)[0], 1)
        code, report = self.compare_cases(method, method, "--inherit-python-env", env=env)
        self.assertEqual((code, report["after"]["passed"]), (0, 1))

    def test_before_timeout_stops_comparison(self):
        test = "    def test_x(self): pass\n"
        slow = "    def test_x(self):\n        import time\n        time.sleep(10)\n"
        code, report = self.compare_cases(slow, test, "--timeout", "2")
        self.assertEqual(code, 1)
        self.assertIn("before timeout", report["reason"])
        self.assertNotIn("after", report)
        self.assertIsNone(report["before"]["exit"])

    def test_compare_timeout_preserves_evidence(self):
        old = "    def test_ok(self): pass\n"
        new = ("    def test_ok(self):\n        import sys, time\n"
               "        print('starting', flush=True)\n"
               "        print('waiting', file=sys.stderr, flush=True)\n        time.sleep(10)\n")
        code, report = self.compare_cases(old, new, "--timeout", "2")
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))
        self.assertEqual(report["before"]["passed"], 1)
        self.assertIn("starting", report["after"]["stdout_tail"])
        self.assertIn("waiting", report["after"]["stderr_tail"])
        self.assertIn("after", report["reason"])
        self.assertTrue(report["argv"])

    def test_compare_rejects_incomplete_runs(self):
        for decorator, body, field in (("@unittest.skip('later')", "pass", "skipped"),
                                       ("@unittest.expectedFailure", "self.fail()", "other"),
                                       ("", "self.fail()", "failed")):
            with self.subTest(field=field):
                test = f"    {decorator}\n    def test_x(self): {body}\n"
                code, report = self.compare_cases(test, test)
                self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))
                self.assertEqual(report["after"][field], ["test_demo.T.test_x"])

    def test_same_directory(self):
        code, report = self.invoke("compare", "--before", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("distinct", report["reason"])

    def test_same_count_replacement(self):
        code, report = self.compare_cases("    def test_price(self): self.fail()\n",
                                          "    def test_other(self): pass\n")
        self.assertEqual(code, 1)
        self.assertEqual(report["missing_failures"], ["test_demo.T.test_price"])
        self.assertEqual(report["added"], ["test_demo.T.test_other"])

    def test_changed_assertion(self):
        code, report = self.compare_cases("    def test_price(self): self.assertEqual(3, 4)\n",
                                          "    def test_price(self): self.assertEqual(3, 3)\n")
        self.assertEqual((code, report["changed"]), (1, ["test_demo.T.test_price"]))

    def test_retained_tests(self):
        test = "    def test_price(self): self.assertEqual(2 + 2, 4)\n"
        code, report = self.compare_cases(test, test + "\n")
        self.assertEqual((code, report["verdict"]), (0, "PROVED"))

    def test_empty_comparison_fails_closed(self):
        code, report = self.compare_cases("    pass\n", "    pass\n")
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))

    def test_deleted_file_does_not_prove_symbol_removal(self):
        self.baseline()
        (self.root / "old.py").unlink()
        code, report = self.invoke("file", "old.py", "removed", "legacy", "--base", "HEAD")
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))

    def test_missing_file_does_not_prove_content_change(self):
        self.baseline()
        (self.root / "old.py").unlink()
        code, report = self.invoke("file", "old.py", "changed", "--base", "HEAD")
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))

    def test_current_text_predicates(self):
        (self.root / "a.txt").write_bytes(b"\xef\xbb\xbfHi\r\nhi\r\nHi\r\n")
        for mode, value, status in (("contains", "Hi", 0), ("absent", "Hi", 1),
                                    ("contains", "HI", 1), ("absent", "HI", 0)):
            with self.subTest(mode=mode, value=value):
                code, report = self.invoke("file", "a.txt", mode, value)
                self.assertEqual(code, status)
                self.assertEqual(report["current"]["first_lines"], [1, 3] if value == "Hi" else [])

    def test_history_predicates(self):
        self.baseline()
        path = self.root / "old.py"
        path.write_bytes(b"legacy = 1\r\n")
        for args in (("changed",), ("introduced", "legacy"), ("removed", "other")):
            self.assertEqual(self.invoke("file", "old.py", *args, "--base", "HEAD")[0], 1)
        path.write_bytes(b"new = 2\n")
        for args in (("changed",), ("introduced", "new"), ("removed", "legacy")):
            self.assertEqual(self.invoke("file", "old.py", *args, "--base", "HEAD")[0], 0)

    def test_same_bytes_and_paths(self):
        (self.root / "input").mkdir()
        ref = Path("input") / "ref.bin"
        (self.root / ref).write_bytes(b"\x00\x01")
        out = self.root / "copy.bin"
        out.write_bytes(b"\x00\x01")
        code, report = self.invoke("file", out.name, "same", str(ref))
        self.assertEqual((code, report["source"]), (0, "input/ref.bin"))
        self.assertEqual(report["actual"], report["expected"])
        out.write_bytes(b"\x00\x02")
        self.assertEqual(self.invoke("file", out.name, "same", str(ref))[0], 1)
        self.assertEqual(self.invoke("file", out.name, "same", out.name)[0], 1)

    def test_reject_absolute_and_parent_paths(self):
        root = self.root.resolve()
        for name in ("../outside.txt", "dir/../a.txt", str(root / "a.txt")):
            with self.subTest(path=name), self.assertRaises(ValueError):
                verify.local(root, name)

    def test_reject_symlinks(self):
        root = self.root.resolve()
        target = root / "target"
        target.write_bytes(b"text")
        link = root / "link"
        try:
            link.symlink_to(target)
        except OSError:
            # Windows can forbid symlink creation without Developer Mode.
            with patch.object(Path, "is_symlink", return_value=True), self.assertRaises(ValueError):
                verify.local(root, link.name)
        else:
            with self.assertRaises(ValueError):
                verify.local(root, link.name)

    def test_wrong_case_cannot_prove_file_claim(self):
        (self.root / "Name.txt").write_bytes(b"data")
        code, report = self.invoke("file", "name.txt", "contains", "data")
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))

    def test_scan_deletion_and_old_assertion(self):
        self.baseline()
        test = self.root / "test_example.py"
        test.write_bytes(b"def test_one():\n    assert answer == 42\n")
        subprocess.run(["git", "add", test.name], cwd=self.root, check=True, capture_output=True)
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "commit", "--no-gpg-sign", "-m", "test"], cwd=self.root, check=True, capture_output=True)
        test.unlink()
        code, report = self.invoke("scan", "--base", "HEAD")
        self.assertEqual(code, 0)
        self.assertIn({"path": test.name, "reason": "file deleted"}, report["review"])
        self.assertIn({"path": test.name, "side": "base", "line": 2,
                       "reason": "assertion removed or rewritten"}, report["review"])

    def test_partial_scan_keeps_useful_results(self):
        self.baseline()
        (self.root / "big.lock").write_bytes(b"x" * 1_000_001)
        (self.root / "test_api.js").write_bytes(b"test.skip('case', fn)")
        code, report = self.invoke("scan", "--base", "HEAD")
        self.assertEqual((code, report["status"]), (2, "partial"))
        self.assertEqual([g["path"] for g in report["unscanned"]], ["big.lock"])
        self.assertIn("skip or focus", [f["reason"] for f in report["review"]])

    def test_explicit_interpreter(self):
        (self.root / "test_ok.py").write_bytes(
            b"import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n")
        code, report = self.invoke("tests", "unittest", "--python", sys.executable, "--expect", "1")
        self.assertEqual((code, report["argv"][0], report["verdict"]), (0, sys.executable, "PROVED"))

    def test_missing_interpreter_does_not_fall_back(self):
        code, report = self.invoke("tests", "pytest", "--python", "missing/python", "--expect", "1")
        self.assertEqual((code, report["verdict"]), (1, "NOT PROVED"))
        self.assertIn("interpreter not found", report["reason"])

    def test_runner_nonzero_exit(self):
        (self.root / "test_one.py").write_bytes(
            b"import unittest\nclass T(unittest.TestCase):\n    def test_x(self): self.fail()\n")
        code, report = self.invoke("tests", "unittest", "--expect", "1")
        self.assertEqual((code, report["exit"], report["verdict"]), (1, 1, "NOT PROVED"))

    def test_runner_count_mismatch(self):
        (self.root / "test_one.py").write_bytes(
            b"import unittest\nclass T(unittest.TestCase):\n    def test_x(self): pass\n")
        code, report = self.invoke("tests", "unittest", "--expect", "2")
        self.assertEqual((code, report["exit"], report["reported_passes"]), (1, 0, 1))

    def test_runner_timeout(self):
        (self.root / "test_one.py").write_bytes(
            b"import time\nprint('started', flush=True)\ntime.sleep(10)\n")
        code, report = self.invoke("tests", "unittest", "--expect", "1", "--timeout", "2")
        self.assertEqual(code, 1)
        self.assertIn("timeout", report["reason"])
        self.assertIn("started", report["stdout_tail"])

    def test_node_rejects_python_argument(self):
        code, report = self.invoke("tests", "node", "--expect", "1", "--python", sys.executable)
        self.assertEqual(code, 1)
        self.assertIn("--python", report["reason"])


if __name__ == "__main__":
    unittest.main()
