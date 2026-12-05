#!/usr/bin/env python3
"""The Linux lane reads the fleet engine pin once, at one resolved commit.

The engine pin lives in `pins/reprobuild.json` of
metacraft-labs/metacraft-github-actions and is read through its mutable `dev`
branch. Reading `.../dev#pins.reprobuild.rev` directly gives a pin with no
commit attached, and a second read (setup-dev-env@dev's own default) can see a
moved branch. The lane must instead resolve `dev` to its locked commit once
(`nix flake metadata --json .../dev`, `.locked.rev`), evaluate
`pins.reprobuild.rev` at that commit, log the pin with that commit, and hand
the one revision to setup-dev-env (`repro-build-pin`).

This is a static check over `.github/workflows/ci-reprobuild.yml`; nothing is
mocked. It passes when:
  1. no step evaluates the pin through the mutable ref (`/dev#pins.`);
  2. exactly one step evaluates `pins.reprobuild.rev`, at a resolved commit;
  3. that step resolves the ref with `nix flake metadata` (`locked.rev`);
  4. every setup-dev-env step receives `repro-build-pin` from that step.
Control: the workflow parses and names setup-dev-env at least once, so a
failure is about the pin, not a missing file.
"""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci-reprobuild.yml"


def main() -> int:
    text = WORKFLOW.read_text()
    failures = []

    # Control: the fixture is the real workflow.
    setup_uses = re.findall(r"uses:\s*metacraft-labs/metacraft-github-actions/setup-dev-env@\S+", text)
    if not setup_uses:
        print(f"control failed: no setup-dev-env step in {WORKFLOW}")
        return 2

    mutable = re.findall(r"metacraft-github-actions/dev#pins\.reprobuild\.rev", text)
    if mutable:
        failures.append(
            f"{len(mutable)} evaluation(s) of pins.reprobuild.rev through the mutable dev ref"
        )
    evaluations = re.findall(r"pins\.reprobuild\.rev", text)
    if len(evaluations) != 1:
        failures.append(f"{len(evaluations)} evaluations of pins.reprobuild.rev, expected exactly 1")
    if not re.search(r"nix flake metadata[^\n]*metacraft-github-actions/dev", text):
        failures.append("dev is never resolved to a locked commit with nix flake metadata")
    blocks = re.split(r"\n\s*- (?:name|uses):", text)
    for block in blocks:
        if "setup-dev-env@" in block and "repro-build-pin" not in block:
            failures.append("a setup-dev-env step does not receive repro-build-pin")
            break

    if failures:
        for f in failures:
            print(f"FAIL: {f}")
        return 1
    print("ok: the engine pin is read once, at one resolved commit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
