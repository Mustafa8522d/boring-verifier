"""Run with python -B -m unittest -v test_verify from the repository root."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import verify


class SummaryTests(unittest.TestCase):
    NODE_TAP = (
        "TAP version 13\nok 1 - totals\nok 2 - export\n1..2\n"
        "# tests 2\n# suites 0\n# pass 2\n# fail 0\n"
        "# cancelled 0\n# skipped 0\n# todo 0\n"
    )

    def test_node_accepts_clean_tap(self):
        self.assertEqual(verify.parse_summary("node", self.NODE_TAP, ""), 2)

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

    def invoke(self, *args):
        p = subprocess.run([sys.executable, "-I", "-B", verify.__file__, "--root", self.root, *args],
                           capture_output=True, text=True, timeout=30)
        self.assertTrue(p.stdout, p.stderr)
        return p.returncode, json.loads(p.stdout)

    def baseline(self):
        (self.root / "old.py").write_bytes(b"legacy = 1\n")
        for args in (["init"], ["add", "old.py"], ["-c", "user.name=Fixture", "-c",
                     "user.email=fixture@example.invalid", "commit", "--no-gpg-sign", "-m", "base"]):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def compare_cases(self, old, new):
        for name, methods in (("before", old), ("after", new)):
            folder = self.root / name
            folder.mkdir()
            (folder / "test_demo.py").write_text("import unittest\nclass T(unittest.TestCase):\n" + methods)
        return self.invoke("--root", str(self.root / "after"), "compare", "--before", str(self.root / "before"))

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


if __name__ == "__main__":
    unittest.main()
