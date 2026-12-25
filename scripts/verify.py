#!/usr/bin/env python3
"""Collect narrowly scoped observations. Python 3.9+, standard library only."""
import argparse
import ast
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def result(ok, **facts):
    return dict(verdict="PROVED" if ok else "NOT PROVED", **facts)


def git(root, *args):
    process = subprocess.run(
        ["git", "--no-pager", "--literal-pathspecs", *args], cwd=root,
        stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"},
    )
    if process.returncode:
        raise ValueError(process.stderr.decode("utf8", "replace").strip() or
                         f"git {args[0]} exited {process.returncode}")
    return process.stdout


def revision(root, base):
    if any(os.environ.get(k) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")):
        raise ValueError("Explicit Git environment overrides need separate verification")
    if git(root, "rev-parse", "--show-prefix").strip():
        raise ValueError("Use the repository root for Git checks")
    if not base or not base.strip():
        raise ValueError("A pre-task Git revision is required")
    return git(root, "rev-parse", "--verify", "--end-of-options",
               base + "^{commit}").decode("ascii").strip()


def local(root, name):
    rel = Path(name)
    if rel.anchor or ".." in rel.parts or not rel.parts:
        raise ValueError("Use a relative file path inside --root")
    path = root / rel
    if path.resolve(strict=False) != path or path.is_symlink():
        raise ValueError(f"Linked path requires separate inspection: {name}")
    if path.exists() and str(path.resolve()) != str(path):
        raise ValueError(f"Use exact file name casing: {path.resolve()}")
    # On case-insensitive macOS volumes realpath can preserve the caller's spelling.
    if sys.platform == "darwin" and path.exists():
        parent = root
        for part in rel.parts:
            if part not in os.listdir(parent):
                raise ValueError(f"Use exact file name casing: {name}")
            parent /= part
    return path


def old_bytes(root, rev, name, limit=None):
    entry = git(root, "ls-tree", "-l", "-z", rev, "--", name)
    if not entry:
        return None
    mode, kind, oid, size = entry.split(b"\t", 1)[0].split()
    if kind != b"blob" or mode == b"120000":
        raise ValueError(f"Baseline is not a regular file: {name}")
    if limit is not None and int(size) > limit:
        raise ValueError("Large baseline file")
    return git(root, "cat-file", "blob", oid.decode("ascii"))


def digest(data):
    if data is None:
        return None
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def lines(data):
    if b"\0" in data:
        raise ValueError("Binary or non-UTF-8 data requires a format-specific check")
    return data.decode("utf-8-sig").replace("\r\n", "\n").split("\n")


def hits(data, literal):
    values = lines(data)
    matches = [i for i, line in enumerate(values, 1) if literal in line]
    return {"matching_lines": len(matches), "first_lines": matches[:10],
            "bytes_checked": len(data)}


def file_check(a):
    path = local(a.root, a.path)
    name = path.relative_to(a.root).as_posix()
    current = path.read_bytes()
    facts = {"path": name, "predicate": a.predicate}
    if a.predicate == "same":
        if not a.value or a.base:
            raise ValueError("Supply a second relative path and no --base")
        other = local(a.root, a.value)
        if path.samefile(other):
            raise ValueError("Both paths reference the same file")
        source = other.read_bytes()
        return result(current == source, **facts, source=other.relative_to(a.root).as_posix(),
                      expected=digest(source), actual=digest(current))
    if a.predicate in ("introduced", "removed", "changed"):
        rev = revision(a.root, a.base)
        previous = old_bytes(a.root, rev, name)
        facts["base"] = rev
        if a.predicate == "changed":
            if a.value is not None:
                raise ValueError("changed takes no literal")
            different = (previous is None or
                         current.replace(b"\r\n", b"\n") != previous.replace(b"\r\n", b"\n"))
            return result(different, **facts, before=digest(previous), after=digest(current),
                          comparison="content ignoring CRLF vs LF")
    elif a.base:
        raise ValueError("Use --base only for introduced, removed or changed")
    if not a.value or any(c in a.value for c in "\r\n\0"):
        raise ValueError("Expected a nonempty, single-line text literal")
    facts["literal"] = a.value
    facts["current"] = hits(current, a.value)
    present = bool(facts["current"]["matching_lines"])
    ok = present == (a.predicate in ("contains", "introduced"))
    if a.predicate in ("introduced", "removed"):
        facts["before"] = hits(previous, a.value) if previous is not None else None
        had = bool(facts["before"] and facts["before"]["matching_lines"])
        ok = ok and (had != present)
    return result(ok, **facts)


TEST_RULES = {
    "skip or focus": r"\b(?:test|it|describe|suite|context)\s*\.\s*(?:skip|only|todo|fixme)\b|"
                     r"\b(?:x(?:it|describe|test)|f(?:it|describe))\s*\(|"
                     r"\b(?:skip(?:if|unless|test)?|xfail|expectedfailure|disabled|ignore)\b",
    "test selection": r"\b(?:testpaths|addopts|testMatch|testRegex|testPathIgnorePatterns|"
                      r"exclude|collect_ignore|norecursedirs|testNamePattern)\b|--(?:ignore|deselect)\b",
}
RULES = {
    "suppressed error": r"\bcatch\b[^{]*\{\s*\}|"
                        r"\b(?:contextlib\.)?suppress\s*\(|\|\|\s*true\b|\.catch\(\s*\(\)\s*=>\s*\{\s*\}",
    "possible stand-in": r"\b(?:mock\w*|fake\w*|dummy\w*|stub\w*|sampleData|placeholder)\b",
    "unfinished work": r"\b(?-i:TODO|FIXME|NotImplementedError)\b",
}
ASSERT = re.compile(r"\bassert(?:\s+(?=\S)|(?:[A-Z_]\w*)?\s*[.(])")
TEST_ASSERT = re.compile(r"\b(?:assert\w*|expect|should|verify|require)\b", re.I)
TEST_PATH = re.compile(r"(?i:(?:^|[/_. -])(?:__tests__|tests?|specs?)(?:[/_. -]|$))|(?:Test|Spec)\.\w+$")
TEST_CONFIG = re.compile(
    r"pyproject\.toml|\.?pytest\.(?:ini|toml)|tox\.ini|setup\.cfg|conftest\.py|package\.json|"
    r"(?:jest|vitest|playwright|cypress|vite|karma|ava)\.config(?:\.[\w.-]+)?|\.mocharc(?:\.\w+)?", re.I)
LITERAL_RETURN = re.compile(
    r"""^\s*return\s+(?:[-+]?(?:[1-9]\d*(?:\.\d+)?|0?\.0*[1-9]\d*)"""
    r"""|'[^']+'|"[^"]+"|\[.+\]|\{.+\})\s*;?\s*(?:#.*|//.*)?$""")


def empty_handlers(source):
    """Yield zero-based, half-open ranges for handlers containing only no-ops."""
    try:
        tree = ast.parse("\n".join(source))
    except (SyntaxError, RecursionError):
        # Incomplete fragments or syntax newer than the helper's Python.
        for start, line in enumerate(source):
            match = re.match(r"^\s*except\b[^:#]*:\s*(.*)", line)
            if not match:
                continue
            end, body = start, match[1]
            while not body.partition("#")[0].strip() and end + 1 < len(source):
                end += 1
                body = source[end]
            if body.partition("#")[0].strip() in ("pass", "..."):
                yield start, end + 1
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and all(
            isinstance(stmt, ast.Pass) or
            (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
             and stmt.value.value is Ellipsis) for stmt in node.body
        ):
            yield node.lineno - 1, node.end_lineno


def signals(name, before, after):
    if Path(name).suffix.lower() in {".md", ".rst", ".mdx"}:
        return []
    old = lines(before or b"")
    new = lines(after or b"")
    matcher = difflib.SequenceMatcher(None, old, new)
    test_path = TEST_PATH.search(name)
    test_scope = test_path or TEST_CONFIG.fullmatch(Path(name).name)
    assertion = TEST_ASSERT if test_path else ASSERT
    rules = {**RULES, **TEST_RULES} if test_scope else RULES
    changed = set()
    deletions = set()
    findings = []
    seen = set()

    def flag(side, i, why):
        if (side, i, why) not in seen:
            seen.add((side, i, why))
            findings.append(dict(path=name, side=side, line=i + 1, reason=why))

    for tag, i, j, k, end in matcher.get_opcodes():
        if tag == "equal":
            continue
        changed.update(range(k, end))
        if tag == "delete":
            deletions.add(k)
        for pos in range(i, j):
            if assertion.search(old[pos]):
                flag("base", pos, "assertion removed or rewritten")
            if re.search(r"\b(?:def\s+test\w*|(?:test|it|describe)\s*\()", old[pos]):
                flag("base", pos, "test definition removed or rewritten")
        for pos in range(k, end):
            line = new[pos]
            for label, pattern in rules.items():
                if re.search(pattern, line, re.I):
                    flag("current", pos, label)
            if assertion.search(line):
                flag("current", pos, "assertion added or rewritten")
            if LITERAL_RETURN.match(line) and not re.search(r"\bfor\s+.+\s+in\s+.+[}\]]", line):
                flag("current", pos, "literal return, check against another input")
    if b"catch" in (after or b""):
        for start, line in enumerate(new):
            if not re.search(r"\bcatch\b[^{]*\{\s*(?://.*)?$", line):
                continue
            end = start + 1
            while end < len(new) and (not new[end].strip() or new[end].lstrip().startswith("//")):
                end += 1
            if end < len(new) and new[end].lstrip().startswith("}") and (
                not changed.isdisjoint(range(start, end + 1))
                or not deletions.isdisjoint(range(start + 1, end + 1))
            ):
                flag("current", start, "suppressed error")
    if name.lower().endswith((".py", ".pyw", ".pyi")) and b"except" in (after or b""):
        for start, end in empty_handlers(new):
            if not changed.isdisjoint(range(start, end)) or not deletions.isdisjoint(range(start + 1, end + 1)):
                flag("current", start, "suppressed error")
    return findings


def scan(a):
    rev = revision(a.root, a.base)
    modified = git(a.root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                   "--name-only", "-z", rev, "--")
    new = git(a.root, "ls-files", "-z", "--others", "--exclude-standard")
    names = sorted(set((modified + new).decode("utf8").split("\0")) - {""})
    flags, gaps = [], []
    for name in names:
        try:
            path = local(a.root, name)
            if TEST_PATH.search(name):
                flags.append(dict(path=name, reason="test path changed"))
            if path.exists() and path.stat().st_size > 1_000_000:
                raise ValueError("Large file")
            before = old_bytes(a.root, rev, name, limit=1_000_000)
            try:
                after = path.read_bytes()
            except FileNotFoundError:
                if before is None:
                    raise ValueError("File vanished during scan")
                after = None
                flags.append(dict(path=name, reason="file deleted"))
            flags.extend(signals(name, before, after))
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            gaps.append(dict(path=name, reason=str(exc)))
    report = dict(status="partial" if gaps else "complete", base=rev,
                  changed_paths=names, review=flags, unscanned=gaps)
    if gaps:
        report["next_step"] = "Keep the findings. Inspect unscanned paths separately. Do not retry unchanged."
    return report


def parse_summary(runner, stdout, stderr):
    if runner == "unittest":
        reports = re.findall(r"(?m)^Ran (\d+) tests? in [0-9.]+s\s*$", stderr)
        if len(reports) == 1 and re.search(r"Ran \d+ tests? in [0-9.]+s\s+OK\s*\Z", stderr):
            return int(reports[0])
    elif runner == "pytest":
        # Only the terminal summary is structured. Logs and warnings can contain counts.
        if stdout.strip():
            summary = stdout.rstrip().splitlines()[-1].strip("= ")
            match = re.fullmatch(r"(\d+) passed(?:, \d+ warnings?)? in [0-9.]+s(?: \([0-9:]+\))?",
                                 summary)
            if match:
                return int(match[1])
    elif runner == "node":
        stdout = stdout.replace("\r\n", "\n")
        stats = {}
        for key in ("tests", "pass", "fail", "cancelled", "skipped", "todo"):
            fields = re.findall(rf"(?m)^# {key} (\d+)$", stdout)
            if len(fields) != 1:
                return None
            stats[key] = int(fields[0])
        if (stats["tests"] == stats["pass"] and
                not any(stats[k] for k in ("fail", "cancelled", "skipped", "todo")) and
                not re.search(r"(?im)^\s*(?:not ok\b|Bail out!|ok\b.*#\s*(?:skip|todo)\b)", stdout)):
            return stats["pass"]
    return None


def excerpt(value):
    if isinstance(value, bytes):
        value = value.decode("utf8", "replace")
    return (value or "")[-1800:]


def python_executable(a):
    if a.python is None:
        return sys.executable
    # Resolving bin/python symlinks can select the system interpreter.
    interpreter = a.root / a.python
    if not interpreter.is_file():
        raise ValueError(f"Python interpreter not found: {interpreter}")
    return str(interpreter)


def tests(a):
    if a.runner == "node" and a.python is not None:
        raise ValueError("--python is only valid for Python runners")
    python = python_executable(a)
    commands = {
        "unittest": [python, "-B", "-m", "unittest", "discover", "-v"],
        "pytest": [python, "-B", "-m", "pytest", "-ra", "--color=no", "-p", "no:cacheprovider"],
        "node": ["node", "--test", "--test-reporter=tap"],
    }
    cmd = commands[a.runner]
    facts = dict(predicate="runner reports the expected count passing without exclusions",
                 argv=cmd, expected=a.expect)
    try:
        p = subprocess.run(cmd, cwd=a.root, timeout=a.timeout, stdin=subprocess.DEVNULL,
                           capture_output=True, encoding="utf8", errors="replace",
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired as exc:
        return result(False, **facts, reason=f"timeout after {a.timeout}s",
                      stdout_tail=excerpt(exc.stdout), stderr_tail=excerpt(exc.stderr))
    except OSError as exc:
        return result(False, **facts, reason=str(exc))
    count = parse_summary(a.runner, p.stdout, p.stderr)
    facts.update(exit=p.returncode, stdout_tail=excerpt(p.stdout), stderr_tail=excerpt(p.stderr))
    if p.returncode:
        return result(False, **facts, reason="nonzero runner exit")
    if count is None:
        return result(False, **facts, reason="missing, ambiguous or non-clean summary")
    facts["reported_passes"] = count
    if count != a.expect or count == 0:
        return result(False, **facts, reason="unexpected or empty test count")
    return result(True, **facts)


def compare(a):
    before = a.before.resolve(strict=True)
    if not before.is_dir() or before.samefile(a.root):
        raise ValueError("Use two distinct project directories")
    cmd = [python_executable(a)]
    if not a.inherit_python_env:
        cmd.append("-I")
    cmd.extend(["-B", str(Path(__file__).with_name("compare.py").absolute())])
    facts = dict(predicate="All baseline unittest methods retained unchanged and all current tests passed",
                 argv=cmd)
    snapshots = []
    for label, folder in (("before", before), ("after", a.root)):
        info = dict(path=str(folder))
        facts[label] = info
        try:
            run = subprocess.run(cmd, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=a.timeout, encoding="utf8", errors="replace")
        except subprocess.TimeoutExpired as exc:
            info.update(exit=None, stdout_tail=excerpt(exc.stdout), stderr_tail=excerpt(exc.stderr))
            return result(False, **facts, reason=f"{label} timeout after {a.timeout}s")
        except OSError as exc:
            return result(False, **facts, reason=f"{label} launch failed: {exc}")
        records = [s[10:] for s in run.stdout.splitlines() if s.startswith("BV_RESULT ")]
        info.update(exit=run.returncode, stderr_tail=excerpt(run.stderr))
        if len(records) != 1 or run.returncode not in (0, 1):
            info["stdout_tail"] = excerpt(run.stdout)
            reason = f"{label} inventory unavailable or ambiguous"
            last = run.stderr.strip().splitlines()
            if last and last[-1].startswith("ValueError: "):
                reason += " — " + last[-1][12:][:240]
            return result(False, **facts, reason=reason)
        data = json.loads(records[0])
        hashes = data["hashes"]
        if not hashes or run.returncode != int(not data["success"]):
            return result(False, **facts, reason=f"{label} exit inconsistent with results")
        info.update(discovered=len(hashes), passed=len(data["passed"]), failed=data["failed"],
                    skipped=data["skipped"], other=data["other"])
        snapshots.append(data)
    old, new = snapshots
    prior, now = old["hashes"], new["hashes"]
    missing = sorted(prior.keys() - now.keys())
    changed = sorted(k for k in prior.keys() & now.keys() if prior[k] != now[k])
    ok = not missing and not changed and len(new["passed"]) == len(now) and facts["after"]["exit"] == 0
    return result(ok, **facts, missing=missing, added=sorted(now.keys() - prior.keys()),
                  changed=changed, missing_failures=sorted(set(old["failed"]) & set(missing)))


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", default=Path.cwd(), type=Path, help="target directory")
    modes = parser.add_subparsers(dest="mode", required=True)
    comparison = modes.add_parser("compare", help="execute two reviewed unittest trees and compare test IDs")
    comparison.add_argument("--before", type=Path, required=True, help="trusted pre-task directory")
    comparison.add_argument("--timeout", type=positive, default=120)
    comparison.add_argument("--python", type=Path, help="trusted interpreter for both runs, relative to --root or absolute")
    comparison.add_argument("--inherit-python-env", action="store_true",
                            help="allow PYTHONPATH and user site packages in both trusted snapshots")
    check = modes.add_parser("file", help="verify one literal or byte comparison")
    check.add_argument("path")
    check.add_argument("predicate", choices=["contains", "absent", "introduced", "removed", "changed", "same"])
    check.add_argument("value", nargs="?", help="literal or second path")
    check.add_argument("--base", help="pre-task Git commit for historical predicates")
    audit = modes.add_parser("scan", help="list changed paths and possible shortcuts for review")
    audit.add_argument("--base", required=True)
    suite = modes.add_parser("tests", help="execute a reviewed local runner and check its summary")
    suite.add_argument("runner", choices=["unittest", "pytest", "node"])
    suite.add_argument("--expect", type=positive, required=True, help="independent expected passing count")
    suite.add_argument("--timeout", type=positive, default=120)
    suite.add_argument("--python", type=Path, help="trusted interpreter path, absolute or relative to --root")
    a = parser.parse_args()
    try:
        a.root = a.root.resolve(strict=True)
        if not a.root.is_dir():
            raise ValueError("Expected a directory for --root")
        outcome = {"scan": scan, "tests": tests, "file": file_check, "compare": compare}[a.mode](a)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        outcome = result(False, reason=str(exc))
    print(json.dumps(dict(root=str(a.root), mode=a.mode, **outcome), ensure_ascii=True, indent=2))
    if outcome.get("unscanned"):
        return 2
    return int(outcome.get("verdict") == "NOT PROVED")


if __name__ == "__main__":
    sys.exit(main())
