# Evidence helper

Requires Python 3.9+ with the standard library. Historical checks also need Git. Replace `VERIFY` with the absolute path to the skill's `scripts/verify.py` and `ROOT` with the directory under review. Run the helper from a trusted location. Use the project's Python interpreter for Python tests. Each invocation prints JSON.

## Compare against the right revision

Choose the last known pre-task commit. For uncommitted work alone this can be `HEAD`. If the agent committed changes, use the earlier SHA. Record the resolved commit. Use the repository root for Git checks.

```text
python -I -B "VERIFY" --root "ROOT" scan --base PRE_TASK_SHA
python -I -B "VERIFY" --root "ROOT" file src/cart.py changed --base PRE_TASK_SHA
python -I -B "VERIFY" --root "ROOT" file src/cart.py introduced "def total(" --base PRE_TASK_SHA
python -I -B "VERIFY" --root "ROOT" file src/cart.py removed "legacy_total" --base PRE_TASK_SHA
```

`scan` lists paths differing between the commit and current disk, including non-ignored untracked files. Findings refer to lines on the indicated side. Review `unscanned` explicitly, including binary data, non-UTF-8 files and files over 1 MB. Inspect the index separately for staged-only claims, e.g. `git diff --cached --no-ext-diff --no-textconv`. Check ignored deliverables directly. Use `git diff --no-ext-diff --no-textconv PRE_TASK_SHA -- PATH` and read the actual untracked files to confirm effects. Scanner rules are heuristic and incomplete. No scan issues or exit code can certify a claim.

Skip and test-selection rules run on recognized test and configuration paths, including `pyproject.toml`, `pytest.ini`, `conftest.py` and Jest configs. Inspect custom test locations and inline tests separately. Ordinary boolean, null and zero returns are omitted from the literal-return rule. Inspect those returns directly if suspicious. The Python handler check uses the syntax tree to find changed handlers containing only `pass` or `...`, including intervening comments. On unsupported syntax it falls back to a limited text check.

`changed` compares file content, ignoring CRLF versus LF. A new file counts as a change. `introduced` requires zero prior matches and at least one now. `removed` requires a prior match and zero now. Both `removed` and `changed` return **NOT PROVED** when the current file is missing. For whole-file deletion verify both the original Git entry and absence on disk separately.

## Current files

```text
python -I -B "VERIFY" --root "ROOT" file report.csv contains "order_id,total"
python -I -B "VERIFY" --root "ROOT" file src/cart.py absent "legacy_total"
python -I -B "VERIFY" --root "ROOT" file delivered.pdf same source/approved.pdf
```

Use exact relative paths within the root. Text predicates use case-sensitive single-line UTF-8 literals and count matching lines. `same` compares all bytes and records both SHA-256 values. Use it only with an independently trusted reference. For semantic equality parse the native formats instead. Check row identities as well as totals, because errors may cancel out.

## Fresh tests

### Compare two unittest snapshots

```sh
python -I -B /path/to/scripts/verify.py --root ./after compare --before ./before
```

Use two distinct trusted project roots, each with its own source and tests. Relative snapshot paths start at the calling directory. Each suite runs with your permissions. Use disposable copies for tests that write files.

Pass `--python` once to select a shared interpreter for both runs. An absolute path avoids ambiguity. A relative interpreter path starts at `--root` (the after snapshot). A missing interpreter fails without fallback.

```sh
python -I -B scripts/verify.py --root ./after compare --before ./before --python .venv/bin/python
python -I -B scripts/verify.py --root ./after compare --before ./before --python .venv/Scripts/python.exe
```

Each child searches its own root first. It adds `src/` as a second import root only when that directory lacks `__init__.py`. For example, in a `src` package, `src.logging` stays separate from top-level `logging`.

Isolated mode ignores `PYTHONPATH` and user site packages by default. Use `--inherit-python-env` only for reviewed environments that require them. The runner removes the automatically prepended verifier script directory in this mode. Check imported module locations in both snapshots, especially with editable installs. A shared dependency path can make both runs exercise the same code.

`--timeout` defaults to 120 seconds per run. A timeout stops comparison and reports which run timed out, its output tails and the command arguments. An after timeout retains the completed before summary.

The JSON lists missing and added test IDs, changed tests and baseline failures missing from the new run. It includes counts, runner exits and stderr excerpts. Multiple failing `subTest` cases count once against the parent test ID. A parent with a skipped subtest cannot count as a pass. Failure takes precedence over a skip.

Exit 0 requires every baseline test ID, unchanged method and class decorator syntax trees and a fully passing current suite. New tests may be added. Exit 1 means insufficient evidence. Review renames and intentional edits.

The runner follows `functools.wraps` to the declaring class, including for inherited methods. It checks decorators along that inheritance path. An unexplained wrapper or direct reassignment of a wrapped test at class or module scope prevents proof. Opaque wrappers, closures, mismatched declarations, empty discovery, duplicate IDs and unavailable source also prevent proof. Inspect runtime patching separately, especially if a method already has decorators.

Inspect decorator implementations, shared helpers, fixture logic, subtest inputs, dependency versions and discovery settings separately. The comparison does not fingerprint these or establish that the implementation meets the original specification.

### Check one runner

First inspect the project and test definitions. These commands execute project code with the current user's permissions. They are not sandboxed. Only use them on trusted targets in an appropriate environment. The helper runs fixed commands, never commands supplied in a report. Avoid exposing sensitive stdout or stderr.

```text
python -I -B "VERIFY" --root "ROOT" tests unittest --expect 12
python -I -B "VERIFY" --root "ROOT" tests pytest --expect 12 --python ".venv/Scripts/python.exe" --timeout 180
python -I -B "VERIFY" --root "ROOT" tests pytest --expect 12 --python ".venv/bin/python"
python -I -B "VERIFY" --root "ROOT" tests node --expect 12
```

For `pytest` and `unittest`, `--python` takes an absolute path or a path relative to `--root`. Use the reviewed project interpreter. The examples show Windows and POSIX layouts. Omitting it uses the helper's interpreter. A missing explicit path fails without falling back. Confirm `argv[0]` in the JSON. Node rejects this option.

Replace 12 with an independently established positive count for this runner and platform. Reconcile test identities against the baseline and required additions. A matching count can hide a substitution. If no trusted count is available, run the project runner directly and determine coverage from the independent inventory. Never copy the observed count into `--expect` to force a match.

For pytest, only the final nonempty stdout line is parsed as a result summary. It must report passes with optional warnings. Earlier log messages such as `0 errors` have no bearing on the verdict. A nonzero exit always fails.

`tests` checks the runner's reported summary, count and exit. It fails closed on unsupported summaries, incomplete runs and common exclusions. It returns the command arguments and the last 1,800 characters of each stream. Inspect the full output directly when needed. Custom reporters, wrappers or forged output can invalidate this check. Compare the actual discovery rules, test bodies and runner with the expected suite before using the evidence.

For other commands record the exact trusted argv, working directory, tool version when relevant, exit status and a decisive excerpt. If the helper cannot verify a format, inspect the original evidence independently.

## Process status

A file or tests check returns 0 for the stated predicate and 1 for insufficient evidence. Always read stdout, including on nonzero exits.

| Exit | Scan result | Action |
|---|---|---|
| 0 | JSON `"status": "complete"` | Inspect `review`. Even a completed scan may flag changes. |
| 2 | JSON `"status": "partial"` | Keep `review` and inspect each relevant `unscanned` entry using another method. Do not retry unchanged. |
| 2 | Usage message without JSON | Correct the invocation using `--help`. |
| 1 | JSON error with a reason | Resolve the missing prerequisite or record the evidence gap. |

Treat crashes and missing JSON as missing evidence. Never infer a passing claim from process status alone.
