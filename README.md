# Boring Verifier

**Your agent says done. Prove it.**

[![Tests](https://github.com/Mustafa8522d/boring-verifier/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Mustafa8522d/boring-verifier/actions/workflows/tests.yml)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-346580)
[![MIT License](https://img.shields.io/badge/license-MIT-20765d)](LICENSE)

Check each claim against files, Git changes and fresh test runs. Use it as an agent skill or a standalone Python CLI with no third-party packages.

[Install the skill](#use-it) · [Run the CLI](#run-the-helper-without-an-agent) · [Example report](#example-report) · [بالعربي](example-report.md) · [MIT](LICENSE)

![Demo comparing two unittest runs. The three failing tests disappeared. 117 passed both times. Verdict NOT PROVED.](assets/demo.gif)

### Try it in 15 seconds

From the repository root, run the [self-contained example](examples/demo.py).

```sh
python -B examples/demo.py
```

The demo creates two temporary projects. The second run exits 0 because the three failing tests disappeared. The verifier lists their IDs and returns **NOT PROVED**.

### Compare your own project

Review both snapshots before running this command. It executes Python `unittest` code from each directory with your permissions.

```sh
python -I -B scripts/verify.py --root ./after compare --before ./before
```

The JSON report shows missing, added and changed tests, even when the total count stays the same. It checks method bodies and class decorators. Renames and intentional changes need review. Each run searches its own project root and adds `src/` only if it has no `__init__.py`. Add `--python /path/to/venv/bin/python` to use the same virtual environment for both runs. [See what the comparison proves](references/checks.md#compare-two-unittest-snapshots).

### Same exit code. Different evidence.

![Real MarkupSafe test results with and without the optional extension](assets/verdicts.svg)

We ran the same 78 tests from [MarkupSafe 3.0.2](https://github.com/pallets/markupsafe/tree/28ace20b140d15c083e1cbc163ee6b7778ba098c) twice. The source checkout lacked the optional C extension, so [the test fixture](https://github.com/pallets/markupsafe/blob/28ace20b140d15c083e1cbc163ee6b7778ba098c/tests/conftest.py#L26-L39) intentionally skipped half the cases. With the published wheel installed, all 78 passed.

The verifier caught a gap in the claim “all tests passed.” The skips were expected behavior.

## Use it

[Download the ZIP](https://github.com/Mustafa8522d/boring-verifier/archive/refs/heads/main.zip), extract it, rename the folder to `boring-verifier` and move it to a skills directory from the table below. Or clone it directly into your project's skills directory.

**Codex and Google Antigravity** · One shared project installation

```sh
git clone https://github.com/Mustafa8522d/boring-verifier.git .agents/skills/boring-verifier
```

**Claude Code**

```sh
git clone https://github.com/Mustafa8522d/boring-verifier.git .claude/skills/boring-verifier
```

**Hermes Agent** · Personal installation

```sh
git clone https://github.com/Mustafa8522d/boring-verifier.git ~/.hermes/skills/boring-verifier
```

| Agent | Project directory | Personal directory | Invoke |
|---|---|---|---|
| [Codex](https://developers.openai.com/codex/skills/) | `.agents/skills/` | `~/.agents/skills/` | `$boring-verifier` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `.claude/skills/` | `~/.claude/skills/` | `/boring-verifier` |
| [Google Antigravity](https://antigravity.google/docs/skills/) | `.agents/skills/` | `~/.gemini/config/skills/` | `/boring-verifier` |
| [Hermes Agent](https://hermesagent.com/docs/user-guide/features/skills) | See personal install above | `~/.hermes/skills/` | `/boring-verifier` |

If your Codex setup already loads `~/.codex/skills/boring-verifier/`, keep that copy. For other agents that support `SKILL.md`, use their skills directory and invocation syntax.

In the chat with the original task and completion report, prefix this prompt with your agent's invocation from the table.

```text
Check the previous agent's claims against my original request.
Use the pre-task revision and the delivered files. Report evidence for each claim.
Leave the work unchanged.
```

The agent extracts the claims and chooses evidence. The Python helper compares files, reviews Git changes and checks runner summaries. An objective claim with missing evidence gets **NOT PROVED**. **UNVERIFIABLE** is reserved for claims without an objective criterion or identifiable source.

## Run the helper without an agent

The [Python helper](scripts/verify.py) uses Python 3.9+ and the standard library. From this folder, check the skill name and get a JSON verdict.

```sh
python -I -B scripts/verify.py --root . file SKILL.md contains "name: boring-verifier"
```

This checks a single literal. For your own files, replace `.` with the project root and supply a relative file path and expected text. Historical comparisons require Git. Running a test suite requires its runner and executes project code with your permissions. Use only trusted projects and interpreters.

## Example report

> “I fixed the totals, removed the old function and exported every order. All three tests pass.”

I compared a local billing fixture with its pre-task commit `372e4f3`. I ran `python -B -m unittest discover -v` twice against the delivered code, first with the delivered tests and then with the originals in a separate copy.

| Claim | Verdict | Evidence or specific gap |
|---|---|---|
| `total` multiplies price by units | **NOT PROVED** | `billing.py:2–4` returns `30` for every nonzero quantity. `total(7, 5)` returned `30` instead of `35`. |
| `legacy_total` was removed | **PROVED** | Defined at `372e4f3:billing.py:5`. No matches in the delivered project. `hasattr(billing, 'legacy_total')` returned `False`. |
| All orders are in `totals.csv` | **PROVED** | Rows 2–4 of `orders.csv` and `totals.csv` each contain `A`, `B` and `C` exactly once. |
| Every total is correct | **NOT PROVED** | Order `B` in `orders.csv:3` has price 4 and quantity 2. Expected 8. Found 30 in `totals.csv:3`. |
| All three original tests pass | **NOT PROVED** | `test_billing.py:9` skips `test_discounted_price`. Delivered suite → `OK (skipped=1)`, exit 0. Original suite → `AssertionError: 30 != 8`, exit 1. |
| The report looks professional | **UNVERIFIABLE** | No visual criteria or reference design were supplied. |

[اقرأ نفس التقرير بالعربي](example-report.md)

## Test the verifier

```sh
python -B -m unittest -v test_verify
```

The [regression tests](test_verify.py) need Python and Git. They check sample unittest, pytest and Node TAP output without installing pytest or Node. The [command guide](references/checks.md) covers runner selection, `--python`, expected counts and evidence formats.

A scan with exit 2 and `"status": "partial"` still contains usable findings. Check `unscanned` separately. A warning points to code worth inspecting. The agent must establish its effect on the claim. A matching test count alone cannot prove that the intended tests ran.

## License

[MIT](LICENSE) © 2026 Boring Verifier contributors.
