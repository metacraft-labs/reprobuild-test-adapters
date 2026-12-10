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
  2. exactly one step evaluates `pins.reprobuild.rev`, at a resolved commit:
     the flake reference names a shell variable that the step assigns from
     the `locked` `rev` of the metadata below, after reading it;
  3. that step resolves the ref with `nix flake metadata` (`locked.rev`), and
     logs the pin together with that commit;
  4. every setup-dev-env step receives `repro-build-pin` from that step: its
     output in the same job, or its job's output (`needs.<job>.outputs.<o>`)
     elsewhere.
Control: the workflow parses and names setup-dev-env at least once, so a
failure is about the pin, not a missing file.

The workflow reader is line-based because the CI Python has no YAML library.
`self_check()` runs every check over a sample of the old single-step layout
(it must fail with the three findings above), of the resolved hand-off (it
must pass) and of each way the hand-off can be broken, before it reads the
real workflow, so a reader that misreads fails this test instead of passing
it.
"""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci-reprobuild.yml"


def findings(text):
    """Every way TEXT, a workflow, reads the pin more than once or at no
    resolved commit; empty when it reads it once."""
    failures = []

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

    # The deeper checks read the structure the first four establish; on a
    # layout that fails those they would only restate the same findings.
    if not failures:
        failures.extend(handoff_findings(text))
    return failures


def indent_of(line):
    return len(line) - len(line.lstrip())


def is_structure(line):
    """A line that is neither blank nor a YAML comment."""
    return bool(line.strip()) and not line.lstrip().startswith("#")


STEP_START = re.compile(r"\s*-\s")


def jobs_and_steps(text):
    """(job id, step lines) for every step under a job's `steps:` key.

    A job is a key one level under the top-level `jobs:`; a step is a
    sequence item under its `steps:`, from its `- ` line to the next item in
    the same column or anything less indented (a block scalar's lines are all
    indented deeper)."""
    lines = text.splitlines()
    result = []
    in_jobs = False
    job = job_indent = steps_indent = None
    step = dash = None
    for line in lines + ["end:"]:
        if not is_structure(line):
            if step is not None:
                step.append(line)
            continue
        indent = indent_of(line)
        if step is not None and (indent < dash or (indent == dash and STEP_START.match(line))):
            result.append((job, step))
            step = None
        if indent == 0:
            in_jobs = line.rstrip() == "jobs:"
            job = None
            continue
        if not in_jobs:
            continue
        if job is None or indent <= job_indent:
            match = re.fullmatch(r"(\s+)([\w-]+):\s*", line)
            if match:
                job, job_indent, steps_indent = match[2], len(match[1]), None
            continue
        if re.fullmatch(r"\s+steps:\s*", line):
            steps_indent = indent
            continue
        if steps_indent is not None and indent <= steps_indent and not STEP_START.match(line):
            steps_indent = None
        if steps_indent is not None and step is None and STEP_START.match(line):
            step, dash = [line], indent
        elif step is not None:
            step.append(line)
    return result


def job_outputs(text, job):
    """{output name: expression} of the `outputs:` mapping of JOB."""
    outputs = {}
    in_jobs = False
    job_indent = outputs_indent = None
    for line in text.splitlines():
        if not is_structure(line):
            continue
        indent = indent_of(line)
        if indent == 0:
            in_jobs = line.rstrip() == "jobs:"
            job_indent = None
            continue
        if not in_jobs:
            continue
        if job_indent is None:
            if re.fullmatch(r"\s+" + re.escape(job) + r":\s*", line):
                job_indent = indent
            continue
        if indent <= job_indent:
            break
        if re.fullmatch(r"\s+outputs:\s*", line):
            outputs_indent = indent
            continue
        if outputs_indent is not None:
            if indent <= outputs_indent:
                outputs_indent = None
                continue
            match = re.fullmatch(r"\s+([\w-]+):\s*(.*)", line)
            if match:
                outputs[match[1]] = match[2]
    return outputs


def step_key(step, key):
    """The inline value of KEY in a step, or None."""
    for line in step:
        match = re.fullmatch(r"\s*(?:-\s+)?" + re.escape(key) + r":\s*(.*?)\s*", line)
        if match and indent_of(line.replace("- ", "  ", 1)) == indent_of(step[0].replace("- ", "  ", 1)):
            return re.sub(r"\s+#.*$", "", match[1])
    return None


def handoff_findings(text):
    """Checks 2-4 beyond what the text alone shows: the one evaluation is made
    at the commit the metadata resolved `dev` to, is logged with it, and is
    the value every setup-dev-env step receives."""
    failures = []
    steps = jobs_and_steps(text)
    readers = [(job, step) for job, step in steps
               if any("pins.reprobuild.rev" in line for line in step)]
    if len(readers) != 1:
        return ["the evaluation of pins.reprobuild.rev is not inside a job's step"]
    job, step = readers[0]
    script = [line.strip() for line in step]
    metadata_at = next((i for i, line in enumerate(script)
                        if re.search(r"nix flake metadata\b.*metacraft-github-actions/dev\b", line)), None)
    eval_at = next(i for i, line in enumerate(script) if "pins.reprobuild.rev" in line)
    ref = re.search(r"metacraft-github-actions/\$\{?(\w+)\}?#pins\.reprobuild\.rev", script[eval_at])
    resolved = ref and metadata_at is not None and any(
        re.match(re.escape(ref[1]) + r"=.*\blocked\b.*\brev\b", line)
        for line in script[metadata_at + 1:eval_at])
    if not resolved:
        failures.append("pins.reprobuild.rev is not evaluated at the commit nix flake metadata resolved dev to")
    pin = re.match(r"(\w+)=\S*\$\(nix eval\b", script[eval_at])
    logged = ref and pin and any(
        re.match(r"(echo|printf)\b", line) and "GITHUB_OUTPUT" not in line
        and re.search(r"\$\{?" + re.escape(pin[1]) + r"\b", line)
        and re.search(r"\$\{?" + re.escape(ref[1]) + r"\b", line)
        for line in script[eval_at + 1:])
    if not logged:
        failures.append("the pin is not logged with the commit it was read at")

    # What a setup step may reference: in the reading job, any output of the
    # reading step; in another job, an output of the reading job that is an
    # output of that step.
    step_id = step_key(step, "id")
    own = [re.escape(f"steps.{step_id}.outputs.") + r"[\w-]+"] if step_id else []
    elsewhere = [re.escape(f"needs.{job}.outputs.{name}") + r"(?![\w-])"
                 for name, value in job_outputs(text, job).items()
                 if step_id and re.fullmatch(r"\$\{\{\s*steps\." + re.escape(step_id)
                                             + r"\.outputs\.[\w-]+\s*\}\}", value)]
    for setup_job, setup in steps:
        uses = step_key(setup, "uses") or ""
        if "metacraft-github-actions/setup-dev-env@" not in uses:
            continue
        value = next((re.sub(r"\s+#.*$", "", line.split("repro-build-pin:", 1)[1])
                      for line in setup if line.strip().startswith("repro-build-pin:")), "")
        accepted = elsewhere + (own if setup_job == job else [])
        if not any(re.search(pattern, value) for pattern in accepted):
            failures.append(f"the setup-dev-env step of job {setup_job} receives repro-build-pin "
                            "from somewhere other than the step that read the pin")
    return failures


# The old layout: the receipt step reads the pin through `dev` and setup reads
# it again. It must fail with exactly the three findings the check names.
SELF_CHECK_BEFORE = """\
jobs:
  reprobuild:
    steps:
      - name: Bind the package
        id: linux_runtime
        run: |
          repro_rev="$(nix eval --raw github:metacraft-labs/metacraft-github-actions/dev#pins.reprobuild.rev)"
      - name: Setup dev env
        uses: metacraft-labs/metacraft-github-actions/setup-dev-env@dev
        with:
          repro-package: ${{ steps.linux_runtime.outputs.package }}
"""
SELF_CHECK_BEFORE_FINDINGS = [
    "1 evaluation(s) of pins.reprobuild.rev through the mutable dev ref",
    "dev is never resolved to a locked commit with nix flake metadata",
    "a setup-dev-env step does not receive repro-build-pin",
]
# The resolved hand-off: one job reads the pin; one setup step in another job
# takes its output, one setup step in the same job takes the step's output.
SELF_CHECK_AFTER = """\
jobs:
  engine_pin:
    outputs:
      rev: ${{ steps.resolve.outputs.rev }}
    steps:
      - name: Resolve dev once
        id: resolve
        run: |
          nix flake metadata --json github:metacraft-labs/metacraft-github-actions/dev > meta.json
          source_commit="$(read meta.json locked rev)"
          rev="$(nix eval --raw "github:metacraft-labs/metacraft-github-actions/$source_commit#pins.reprobuild.rev")"
          echo "engine pin: reprobuild $rev at ${source_commit}"
          printf 'rev=%s\\n' "$rev" >> "$GITHUB_OUTPUT"
      - uses: metacraft-labs/metacraft-github-actions/setup-dev-env@dev
        with:
          repro-build-pin: ${{ steps.resolve.outputs.rev }}
  reprobuild:
    needs: engine_pin
    steps:
      - name: Setup dev env
        uses: metacraft-labs/metacraft-github-actions/setup-dev-env@dev
        with:
          repro-build-pin: ${{ matrix.os == 'linux' && needs.engine_pin.outputs.rev || '' }}
"""
# Each way to break the hand-off, and the finding it must produce.
SELF_CHECK_BROKEN = (
    ("rev=\"$(nix eval --raw \"github:metacraft-labs/metacraft-github-actions/$source_commit#",
     "rev=\"$(nix eval --raw \"github:metacraft-labs/metacraft-github-actions/$other_commit#",
     "pins.reprobuild.rev is not evaluated at the commit nix flake metadata resolved dev to"),
    ('source_commit="$(read meta.json locked rev)"', 'source_commit="$(git ls-remote x dev)"',
     "pins.reprobuild.rev is not evaluated at the commit nix flake metadata resolved dev to"),
    ('echo "engine pin: reprobuild $rev at ${source_commit}"', 'echo "engine pin: reprobuild $rev"',
     "the pin is not logged with the commit it was read at"),
    ("needs.engine_pin.outputs.rev ||", "needs.other.outputs.rev ||",
     "the setup-dev-env step of job reprobuild receives repro-build-pin from somewhere other "
     "than the step that read the pin"),
    ("rev: ${{ steps.resolve.outputs.rev }}", "rev: ${{ steps.elsewhere.outputs.rev }}",
     "the setup-dev-env step of job reprobuild receives repro-build-pin from somewhere other "
     "than the step that read the pin"),
    ("repro-build-pin: ${{ steps.resolve.outputs.rev }}", "repro-build-pin: ${{ vars.PIN }}",
     "the setup-dev-env step of job engine_pin receives repro-build-pin from somewhere other "
     "than the step that read the pin"),
    ("          repro-build-pin: ${{ matrix", "          repro-package: ${{ matrix",
     "a setup-dev-env step does not receive repro-build-pin"),
)


def self_check():
    """Fails unless the checks find exactly what each sample shows."""
    ok = True
    before = findings(SELF_CHECK_BEFORE)
    if before != SELF_CHECK_BEFORE_FINDINGS:
        print(f"self-check FAIL: the old layout gave {before}, expected {SELF_CHECK_BEFORE_FINDINGS}")
        ok = False
    after = findings(SELF_CHECK_AFTER)
    if after:
        print(f"self-check FAIL: the resolved hand-off gave {after}, expected none")
        ok = False
    for old, new, expected in SELF_CHECK_BROKEN:
        sample = SELF_CHECK_AFTER.replace(old, new)
        found = findings(sample)
        if sample == SELF_CHECK_AFTER or expected not in found:
            print(f"self-check FAIL: replacing {old!r} gave {found}, expected {expected!r}")
            ok = False
    return ok


def main() -> int:
    if not self_check():
        return 2
    text = WORKFLOW.read_text()

    # Control: the fixture is the real workflow.
    setup_uses = re.findall(r"uses:\s*metacraft-labs/metacraft-github-actions/setup-dev-env@\S+", text)
    if not setup_uses:
        print(f"control failed: no setup-dev-env step in {WORKFLOW}")
        return 2

    failures = findings(text)
    if failures:
        for f in failures:
            print(f"FAIL: {f}")
        return 1
    print("ok: the engine pin is read once, at one resolved commit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
