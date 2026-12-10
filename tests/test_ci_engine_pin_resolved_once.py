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
  4. every setup-dev-env (and setup-reprobuild) step receives
     `repro-build-pin` from that step: an output the step writes from the
     evaluated pin, in the same job, or its job's output
     (`needs.<job>.outputs.<o>`) in a job that needs it; a matrix job may
     guard it to its Linux legs (`matrix.os == 'linux' && ... || ''`), whose
     other legs then install setup's own pin. Those legs must run when the
     reading job fails (the job's `if:` runs it whatever its needs did), and a
     job that runs then must fail every leg taking the pin, before setup, when
     the reading job did not succeed or handed nothing: a Linux leg never falls
     back to setup's own read of the pin.
Control: the workflow parses and names setup-dev-env at least once, so a
failure is about the pin, not a missing file.

The workflow reader is line-based because the CI Python has no YAML library.
It follows one data path by name (the variable the pin is evaluated into, the
output written from it); a later line that overwrites that variable or output
is beyond it, and is left to review and the live receipt check.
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
            match = re.fullmatch(r"(\s+)([\w-]+):\s*(?:#.*)?", line)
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


def job_lines(text, job):
    """The lines of JOB, a key one level under the top-level `jobs:`."""
    lines = text.splitlines()
    in_jobs = False
    start = job_indent = None
    for i, line in enumerate(lines):
        if not is_structure(line):
            continue
        indent = indent_of(line)
        if start is not None and indent <= job_indent:
            return lines[start:i]
        if indent == 0:
            in_jobs = line.rstrip() == "jobs:"
            continue
        if in_jobs and start is None and re.fullmatch(r"\s+" + re.escape(job) + r":\s*(?:#.*)?", line):
            start, job_indent = i, indent
    return lines[start:] if start is not None else []


def job_key(text, job, key):
    """(inline value, child lines) of KEY directly under JOB; (None, [])
    when JOB has no such key."""
    lines = job_lines(text, job)
    keys = [line for line in lines[1:] if is_structure(line)]
    if not keys:
        return None, []
    column = indent_of(keys[0])
    for i, line in enumerate(lines):
        match = re.fullmatch(r"\s*" + re.escape(key) + r":\s*(.*?)\s*", line)
        if match and indent_of(line) == column:
            children = []
            for child in lines[i + 1:]:
                if is_structure(child) and indent_of(child) <= column:
                    break
                if is_structure(child):
                    children.append(child)
            return re.sub(r"\s+#.*$", "", match[1]), children
    return None, []


def job_outputs(text, job):
    """{output name: expression} of the `outputs:` mapping of JOB."""
    outputs = {}
    for line in job_key(text, job, "outputs")[1]:
        match = re.fullmatch(r"\s+([\w-]+):\s*(.*?)\s*", line)
        if match:
            outputs[match[1]] = re.sub(r"\s+#.*$", "", match[2])
    return outputs


def job_needs(text, job):
    """The jobs JOB needs: `needs: a`, `needs: [a, b]` or a block list."""
    inline, children = job_key(text, job, "needs")
    if inline:
        return set(re.findall(r"[\w-]+", inline))
    return {re.sub(r"^\s*-\s*", "", child).strip() for child in children
            if re.match(r"\s*-\s", child)}


def job_has_os_matrix(text, job):
    """Whether JOB's `strategy.matrix` has an `os` dimension, so that a
    `matrix.os == 'linux'` guard can be true."""
    children = job_key(text, job, "strategy")[1]
    at = next((i for i, line in enumerate(children) if re.fullmatch(r"\s+matrix:.*", line)), None)
    if at is None:
        return False
    column = indent_of(children[at])
    for line in children[at + 1:]:
        if indent_of(line) <= column:
            break
        if re.match(r"\s*(?:-\s+)?os:", line):
            return True
    return False


def step_key(step, key):
    """The inline value of KEY in a step, or None."""
    for line in step:
        match = re.fullmatch(r"\s*(?:-\s+)?" + re.escape(key) + r":\s*(.*?)\s*", line)
        if match and indent_of(line.replace("- ", "  ", 1)) == indent_of(step[0].replace("- ", "  ", 1)):
            return re.sub(r"\s+#.*$", "", match[1])
    return None


# The actions that install Reprobuild and so take `repro-build-pin`.
PIN_CONSUMERS = re.compile(r"metacraft-github-actions/(setup-dev-env|setup-reprobuild)@")


def handoff_findings(text):
    """Checks 2-4 beyond what the text alone shows: the one evaluation is made
    at the commit the metadata resolved `dev` to, is logged with it, is what
    the step outputs, and is the value every setup step receives."""
    failures = []
    steps = jobs_and_steps(text)
    readers = [(job, step) for job, step in steps
               if any("pins.reprobuild.rev" in line for line in step)]
    if len(readers) != 1:
        return ["the evaluation of pins.reprobuild.rev is not inside a job's step"]
    job, step = readers[0]
    # A YAML or shell comment is no command.
    script = [line.strip() for line in step if not line.strip().startswith("#")]
    metadata_at = next((i for i, line in enumerate(script)
                        if re.search(r"nix flake metadata\b.*metacraft-github-actions/dev\b", line)), None)
    eval_at = next((i for i, line in enumerate(script) if "pins.reprobuild.rev" in line), None)
    if eval_at is None:
        return ["pins.reprobuild.rev appears only in a comment"]
    ref = re.search(r"metacraft-github-actions/\$\{?(\w+)\}?#pins\.reprobuild\.rev", script[eval_at])
    resolved = ref and metadata_at is not None and metadata_at < eval_at and any(
        re.match(re.escape(ref[1]) + r"=.*\blocked\b.*\brev\b", line)
        for line in script[metadata_at + 1:eval_at])
    if not resolved:
        failures.append("pins.reprobuild.rev is not evaluated at the commit nix flake metadata resolved dev to")
    pin = re.match(r"(\w+)=\S*\$\(nix eval\b", script[eval_at])

    def names(variable, line):
        return re.search(r"\$\{?" + re.escape(variable) + r"\b", line)

    logged = ref and pin and any(
        re.match(r"(echo|printf)\b", line) and "GITHUB_OUTPUT" not in line
        and names(pin[1], line) and names(ref[1], line)
        for line in script[eval_at + 1:])
    if not logged:
        failures.append("the pin is not logged with the commit it was read at")
    # The step outputs that carry the evaluated pin: `<key>=` written to
    # GITHUB_OUTPUT from the pin's variable.
    pin_keys = set()
    for line in script[eval_at + 1:] if pin else []:
        written = re.match(r"(?:echo|printf)\s+['\"]?([\w-]+)=", line)
        if written and "GITHUB_OUTPUT" in line and names(pin[1], line):
            pin_keys.add(written[1])
    if not pin_keys:
        failures.append("the step that read the pin does not output it")

    # What a setup step may receive: in the reading job, an output of the
    # reading step that carries the pin; in another job that needs the
    # reading job, an output of that job which is such a step output. A job
    # with a matrix may hand it to its Linux legs only.
    step_id = step_key(step, "id")
    own = {f"steps.{step_id}.outputs.{key}" for key in pin_keys} if step_id else set()
    elsewhere = {f"needs.{job}.outputs.{name}"
                 for name, value in job_outputs(text, job).items()
                 if step_id and any(re.fullmatch(r"\$\{\{\s*" + re.escape(o) + r"\s*\}\}", value)
                                    for o in own)}
    for setup_job, setup in steps:
        uses = step_key(setup, "uses") or ""
        action = PIN_CONSUMERS.search(uses)
        if not action:
            continue
        values = [re.sub(r"\s+#.*$", "", line.split("repro-build-pin:", 1)[1]).strip()
                  for line in setup if line.strip().startswith("repro-build-pin:")]
        value = values[0].strip("'\"") if len(values) == 1 else ""
        expression = re.fullmatch(r"\$\{\{(.*)\}\}", value)
        expression = " ".join(expression[1].split()) if expression else ""
        refs = own if setup_job == job else elsewhere
        accepted = set(refs)
        if job_has_os_matrix(text, setup_job):
            accepted |= {f"matrix.os == 'linux' && {r} || ''" for r in refs}
        where = f"the {action[1]} step of job {setup_job}"
        if expression not in accepted:
            failures.append(f"{where} receives repro-build-pin from somewhere other "
                            "than the step that read the pin")
        elif setup_job != job and job not in job_needs(text, setup_job):
            failures.append(f"{where} receives the pin from job {job}, which its job does not need")
        elif setup_job != job:
            failures.extend(leg_findings(text, steps, job, setup_job, setup, expression))
    return failures


def runs_whatever_needs_did(condition):
    """Whether a job `if:` runs the job even when a job it needs failed."""
    return bool(condition) and bool(re.search(r"\b(?:always|cancelled|failure)\(\)", condition))


def leg_findings(text, steps, job, setup_job, setup, expression):
    """A job taking the pin from JOB must not skip legs that do not use it,
    and must not let a leg that does use it run without it.

    A Linux-guarded hand-off means the job has other legs, which install
    setup's own pin and so must run when JOB fails: the job's `if:` must not
    be skipped on a failed need. A job that runs when JOB failed must, before
    its setup step, fail every leg that takes the pin when JOB did not succeed
    or its output is empty: a step (unguarded, or guarded to the Linux legs)
    that reads `needs.JOB.result` and the handed-in output and exits 1.
    Otherwise setup receives an empty value and reads its own pin."""
    failures = []
    condition = job_key(text, setup_job, "if")[0]
    guarded = expression.startswith("matrix.os == 'linux' && ")
    if guarded and not runs_whatever_needs_did(condition):
        failures.append(f"job {setup_job} skips its non-Linux legs, which do not use the pin, "
                        f"when job {job} fails")
    if not runs_whatever_needs_did(condition):
        return failures
    handed = re.search(r"needs\.[\w-]+\.outputs\.[\w-]+", expression)[0]
    job_steps = [step for name, step in steps if name == setup_job]
    before = job_steps[:next(i for i, step in enumerate(job_steps) if step is setup)]
    for step in before:
        gate = step_key(step, "if")
        body = [line for line in step if not line.strip().startswith("#")]
        if (gate in (None, "matrix.os == 'linux'", "${{ matrix.os == 'linux' }}")
                and any(f"needs.{job}.result" in line for line in body)
                and any(handed in line for line in body)
                and any(re.search(r"\bexit\s+1\b", line) for line in body)):
            return failures
    failures.append(f"a leg of job {setup_job} that takes the pin can run without it: no step "
                    f"before setup fails it when job {job} did not succeed")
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
    if: ${{ !cancelled() }}
    strategy:
      matrix:
        os: [linux, macos]
    steps:
      - name: Require the engine pin
        if: matrix.os == 'linux'
        env:
          RESULT: ${{ needs.engine_pin.result }}
          PIN: ${{ needs.engine_pin.outputs.rev }}
        run: |
          [ "$RESULT" = success ] && [ -n "$PIN" ] || { echo "::error::no engine pin"; exit 1; }
      - name: Setup dev env
        uses: metacraft-labs/metacraft-github-actions/setup-dev-env@dev
        with:
          repro-build-pin: ${{ matrix.os == 'linux' && needs.engine_pin.outputs.rev || '' }}
  downstream:
    needs: [engine_pin]
    steps:
      - uses: metacraft-labs/metacraft-github-actions/setup-dev-env@dev
        with:
          repro-build-pin: ${{ needs.engine_pin.outputs.rev }}  # the hand-off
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
    # The step outputs the commit, not the pin it evaluated.
    ('"$rev" >> "$GITHUB_OUTPUT"', '"$source_commit" >> "$GITHUB_OUTPUT"',
     "the step that read the pin does not output it"),
    # A job hands on an output it does not need, so it receives an empty value.
    ("  downstream:\n    needs: [engine_pin]\n", "  downstream:\n",
     "the setup-dev-env step of job downstream receives the pin from job engine_pin, "
     "which its job does not need"),
    ("    needs: engine_pin\n    if:", "    needs: other\n    if:",
     "the setup-dev-env step of job reprobuild receives the pin from job engine_pin, "
     "which its job does not need"),
    # A Linux guard in a job with no matrix is always false.
    ("repro-build-pin: ${{ needs.engine_pin.outputs.rev }}  # the hand-off",
     "repro-build-pin: ${{ matrix.os == 'linux' && needs.engine_pin.outputs.rev || '' }}",
     "the setup-dev-env step of job downstream receives repro-build-pin from somewhere other "
     "than the step that read the pin"),
    # A Linux guard in a matrix with no os dimension is always false.
    ("        os: [linux, macos]\n", "        arch: [x64, arm64]\n",
     "the setup-dev-env step of job reprobuild receives repro-build-pin from somewhere other "
     "than the step that read the pin"),
    # The non-Linux legs are skipped when engine_pin fails.
    ("    if: ${{ !cancelled() }}\n", "",
     "job reprobuild skips its non-Linux legs, which do not use the pin, when job engine_pin fails"),
    # A Linux leg runs on when engine_pin failed, and setup reads its own pin.
    ("          [ \"$RESULT\" = success ] && [ -n \"$PIN\" ] || { echo \"::error::no engine pin\"; exit 1; }",
     "          echo \"$RESULT $PIN\"",
     "a leg of job reprobuild that takes the pin can run without it: no step before setup "
     "fails it when job engine_pin did not succeed"),
    ("        if: matrix.os == 'linux'\n        env:\n          RESULT", "        if: matrix.os == 'macos'\n        env:\n          RESULT",
     "a leg of job reprobuild that takes the pin can run without it: no step before setup "
     "fails it when job engine_pin did not succeed"),
    ("          RESULT: ${{ needs.engine_pin.result }}\n", "",
     "a leg of job reprobuild that takes the pin can run without it: no step before setup "
     "fails it when job engine_pin did not succeed"),
    # Another guard, or another output of the right job.
    ("matrix.os == 'linux' && needs", "matrix.os == 'macos' && needs",
     "the setup-dev-env step of job reprobuild receives repro-build-pin from somewhere other "
     "than the step that read the pin"),
    ("repro-build-pin: ${{ needs.engine_pin.outputs.rev }}  # the hand-off",
     "repro-build-pin: ${{ needs.engine_pin.outputs.source-commit }}",
     "the setup-dev-env step of job downstream receives repro-build-pin from somewhere other "
     "than the step that read the pin"),
    # `dev` resolved only in a comment.
    ("          nix flake metadata --json", "          # nix flake metadata --json",
     "pins.reprobuild.rev is not evaluated at the commit nix flake metadata resolved dev to"),
    # setup-reprobuild installs the engine too.
    ("  downstream:\n    needs: [engine_pin]\n    steps:\n",
     "  downstream:\n    needs: [engine_pin]\n    steps:\n"
     "      - uses: metacraft-labs/metacraft-github-actions/setup-reprobuild@dev\n",
     "the setup-reprobuild step of job downstream receives repro-build-pin from somewhere other "
     "than the step that read the pin"),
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
