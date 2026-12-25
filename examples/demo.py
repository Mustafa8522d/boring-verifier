"""Reproduce a green test run with three missing failures. No network or dependencies."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def demo():
    helper = Path(__file__).resolve().parents[1] / "scripts" / "verify.py"
    with TemporaryDirectory() as tmp:
        old, new = (Path(tmp) / name for name in ("before", "after"))
        for folder, count in ((old, 120), (new, 117)):
            folder.mkdir()
            (folder / "cart.py").write_text("def total(qty):\n    return min(qty, 117) * 2\n")
            tests = "import unittest\nfrom cart import total\nclass Cart(unittest.TestCase):\n"
            for n in range(1, count + 1):
                tests += f"    def test_qty_{n}(self): self.assertEqual(total({n}), {n * 2})\n"
            (folder / "test_cart.py").write_text(tests)
        p = subprocess.run([sys.executable, "-I", "-B", helper, "--root", new, "compare",
                            "--before", old], capture_output=True, text=True, check=False)
        if not p.stdout:
            raise RuntimeError(p.stderr)
        data = json.loads(p.stdout)
        if p.returncode != 1 or len(data.get("missing_failures", [])) != 3:
            raise RuntimeError(data)
        print("Claim: All three failures were fixed.")
        for label in ("before", "after"):
            row = data[label]
            print(f"{label:6}  {row['discovered']} tests  {row['passed']} passed  "
                  f"{len(row['failed'])} failed  exit {row['exit']}")
        for key in data["missing_failures"]:
            print(f"Missing  {key}")
        print(data["verdict"])


if __name__ == "__main__":
    demo()
