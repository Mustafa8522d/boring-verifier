# Boring Verifier

An agent skill and a standalone Python helper for checking an agent's completion report against the original task, source files and actual outputs. Each claim gets a verdict and the evidence behind it. The helper needs no third-party Python packages.

> “I fixed the totals, removed the old function and exported every order. All three tests pass.”

The test command exited 0. One of the three tests had been disabled. Running the original suite against the delivered code exposed the wrong total.

## Example report · Order totals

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

## Use it

Copy the whole `boring-verifier` folder into your agent's skills directory. Keep [SKILL.md](SKILL.md) at the top of the folder alongside `scripts/` and `references/`.

| Agent | Project directory | Personal directory | Invoke |
|---|---|---|---|
| [Codex](https://developers.openai.com/codex/skills/) | `.agents/skills/` | `~/.agents/skills/` | `$boring-verifier` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `.claude/skills/` | `~/.claude/skills/` | `/boring-verifier` |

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

## Test the verifier

```sh
python -B -m unittest -v test_verify
```

The [regression tests](test_verify.py) need Python and Git. They check sample unittest, pytest and Node TAP output without installing pytest or Node. The [command guide](references/checks.md) covers runner selection, `--python`, expected counts and evidence formats.

A scan with exit 2 and `"status": "partial"` still contains usable findings. Check `unscanned` separately. A warning points to code worth inspecting. The agent must establish its effect on the claim. A matching test count alone cannot prove that the intended tests ran.

## License

[MIT](LICENSE) © 2026 Boring Verifier contributors.
