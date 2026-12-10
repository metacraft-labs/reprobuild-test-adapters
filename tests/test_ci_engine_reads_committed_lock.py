#!/usr/bin/env python3
"""Compile the lock reader CI runs and read the shipping repro.lock.

Every CI lane runs the fleet Reprobuild pin, `pins/reprobuild.json` in
metacraft-labs/metacraft-github-actions: the engine setup-dev-env installs
when a workflow names none of its own, and the Linux lane's Nix package of the
same revision. The workflows must not choose one (no repro-version, bootstrap
sibling pin or literal `github:metacraft-labs/reprobuild/<sha>`). The one
`repro-build-pin` they may pass is the hand-off of the pin itself: the `rev`
output of the `engine_pin` job, which resolves metacraft-github-actions' `dev`
once to its locked commit (`nix flake metadata`) and evaluates the pin at that
commit, and writes that evaluated value as `rev`, so setup reads no second,
possibly moved, copy of it. The job passing it on must need `engine_pin`, and
only a job whose matrix has an `os` dimension may guard it to its Linux legs;
otherwise setup receives an empty value and reads its own pin. Any other
`repro-build-pin` value, or that value where those conditions fail, is an
override and is refused.

The workflow reader is line-based (the CI Python has no YAML library), and
`self_check()` runs it over samples of the accepted hand-off and of each
refused override before it reads the real workflows. It follows the pin's
variable and the `rev` output by name; a later line that overwrites either is
beyond it, and is left to review and the receipt check at run time.

The revision is `--revision` (CI passes setup-dev-env's `repro-commit`
output), or else the `rev` of `--pin` (default: the sibling
metacraft-github-actions checkout's pins/reprobuild.json).
The ../reprobuild sibling that repro.lock pins is a source dependency
(ct_test_interface), not an engine, so its reader is not exercised here; it
only supplies the Git object database the pinned revision is read from.

That engine must read the schema the lock is written in. An engine that reads
only an older schema fails every lane with "unsupported lock schema ...
(expected ...v2)".

No engine, parser, filesystem or compiler is mocked (so there is no mock to
justify under the workspace rules). The sibling Reprobuild Git object database
supplies exact immutable source revisions; no checkout is moved. Run in the dev
shell with the sibling repository available (a revision the clone lacks is an
error, not a skip). This checks reader compatibility on this host; it does not
claim native bootstrap qualification for other operating systems.
"""
import argparse
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PROBE = '''import std/os
import repro_lock
let text = readFile(paramStr(1))
let solved = parseSolvedGraphLock(text)
let locked = parseLockedDependencies(text)
doAssert solved.packages.len == locked.packages.len
# Both readers are on the build/publication path; neither may accept a
# partial lock silently after a schema migration.
echo "packages=", solved.packages.len, " deps=", locked.deps.len
'''
V2_CONTROL = '''schema = "reprobuild.solved-graph-lock.v2"
[lock]
platform = "amd64-linux"
optimal = false
inputs_digest = "fnv1a64:0123456789abcdef"
variants = []
packages = []
deps = []
'''
# Workflow inputs that would replace the pinned engine or the sibling
# revisions it is built against.
OVERRIDES = ('repro-version', 'repro-build-pin', 'repro-runquota-pin',
             'repro-io-mon-pin', 'repro-stackable-hooks-pin', 'repro-posix-io-mon-pin')
FULL_SHA = re.compile(r'[0-9a-f]{40}')
# The hand-off of the pin the workflow read once: the job that resolves it,
# and the expressions that pass its revision to setup-dev-env (the matrix job
# hands it to its Linux legs only).
HANDOFF_JOB = 'engine_pin'
HANDOFF = f'needs.{HANDOFF_JOB}.outputs.rev'
HANDOFFS = (HANDOFF, f"matrix.os == 'linux' && {HANDOFF} || ''")


def indent_of(line):
    return len(line) - len(line.lstrip())


def is_structure(line):
    """A line that is neither blank nor a YAML comment."""
    return bool(line.strip()) and not line.lstrip().startswith('#')


def expression(value):
    """The `${{ }}` expression of an inline YAML value, whitespace collapsed;
    None for anything else (a literal is never the hand-off)."""
    value = re.sub(r'\s+#.*$', '', value).strip().strip('\'"')
    match = re.fullmatch(r'\$\{\{(.*)\}\}', value)
    return ' '.join(match[1].split()) if match else None


def job_lines(lines, job):
    """The lines of the job JOB under the top-level `jobs:` key."""
    start = None
    in_jobs = False
    for i, line in enumerate(lines):
        if not is_structure(line):
            continue
        if indent_of(line) == 0:
            in_jobs = line.rstrip() == 'jobs:'
            continue
        if in_jobs and start is None and re.fullmatch(r'\s+' + re.escape(job) + r':\s*(?:#.*)?', line):
            start = i
            job_indent = indent_of(line)
            continue
        if start is not None and indent_of(line) <= job_indent:
            return lines[start:i]
    return lines[start:] if start is not None else []


def handoff_problem(text):
    """None when the workflow has the job that hands off the pin, else why
    not: its `rev` output is a step's `rev` output, and that step resolves
    `dev` with `nix flake metadata`, evaluates `pins.reprobuild.rev` at a
    revision, not at `dev`, and writes the evaluated value as `rev`."""
    lines = job_lines(text.splitlines(), HANDOFF_JOB)
    if not lines:
        return f'no {HANDOFF_JOB} job resolves the pin once'
    step_id = None
    outputs_indent = None
    for line in lines:
        if not is_structure(line):
            continue
        if re.fullmatch(r'\s+outputs:\s*', line):
            outputs_indent = indent_of(line)
            continue
        if outputs_indent is not None:
            if indent_of(line) <= outputs_indent:
                outputs_indent = None
            else:
                match = re.fullmatch(r'\s+rev:\s*(.*)', line)
                found = match and re.fullmatch(r'steps\.([\w-]+)\.outputs\.rev',
                                               expression(match[1]) or '')
                if found:
                    step_id = found[1]
    if step_id is None:
        return f'the {HANDOFF_JOB} job has no rev output from a step\'s rev output'
    step = None
    for i, line in enumerate(lines):
        if re.fullmatch(r'\s*(?:-\s+)?id:\s*' + re.escape(step_id) + r'\s*', line):
            # The step is the sequence item holding the `id:` key: from its
            # `- ` line to the next item in the same column or anything less
            # indented (a block scalar's lines are all indented deeper).
            begin = i
            while begin > 0 and not re.match(r'\s*-\s', lines[begin]):
                begin -= 1
            dash = indent_of(lines[begin])
            end = i + 1
            while end < len(lines):
                line = lines[end]
                if is_structure(line) and (indent_of(line) < dash or (
                        indent_of(line) == dash and re.match(r'\s*-\s', line))):
                    break
                end += 1
            step = lines[begin:end]
            break
    if step is None:
        return f'no step of the {HANDOFF_JOB} job has id {step_id}'
    # A YAML or shell comment is no command.
    step = [l.strip() for l in step if not l.strip().startswith('#')]
    resolves = any(re.search(r'nix flake metadata\b.*metacraft-github-actions/dev\b', l) for l in step)
    evaluations = [l for l in step if 'pins.reprobuild.rev' in l]
    at_revision = bool(evaluations) and all(
        re.search(r'nix eval\b', l) and '/dev#' not in l for l in evaluations)
    if not (resolves and at_revision):
        return (f'step {step_id} of the {HANDOFF_JOB} job does not evaluate the pin at the '
                'commit nix flake metadata resolved dev to')
    pin = re.match(r'(\w+)=\S*\$\(nix eval\b.*pins\.reprobuild\.rev', evaluations[0])
    outputs_pin = pin and any(
        re.match(r"(?:echo|printf)\s+['\"]?rev=", l) and 'GITHUB_OUTPUT' in l
        and re.search(r'\$\{?' + re.escape(pin[1]) + r'\b', l) for l in step)
    if not outputs_pin:
        return f'step {step_id} of the {HANDOFF_JOB} job does not output the pin it evaluated as rev'
    return None


def job_of(text, offset):
    """(name, lines) of the job holding the character at OFFSET."""
    lines = text[:offset].splitlines()
    column = None
    in_jobs = False
    name = None
    for line in lines:
        if not is_structure(line):
            continue
        if indent_of(line) == 0:
            in_jobs = line.rstrip() == 'jobs:'
            column = name = None
            continue
        if in_jobs and column is None:
            column = indent_of(line)
        if in_jobs and indent_of(line) == column:
            key = re.match(r'\s*([\w-]+):', line)
            name = key[1] if key else None
    return name, job_lines(text.splitlines(), name) if name else []


def job_needs_handoff(job):
    """Whether the job's `needs:` (inline, flow or block list) names the
    hand-off job."""
    lines = [l for l in job if is_structure(l)]
    if len(lines) < 2:
        return False
    column = indent_of(lines[1])
    for i, line in enumerate(lines):
        match = re.fullmatch(r'\s*needs:\s*(.*?)\s*', line)
        if match and indent_of(line) == column:
            if match[1]:
                return HANDOFF_JOB in re.findall(r'[\w-]+', re.sub(r'\s+#.*$', '', match[1]))
            items = []
            for child in lines[i + 1:]:
                if indent_of(child) <= column:
                    break
                items.append(re.sub(r'^\s*-\s*', '', child).strip())
            return HANDOFF_JOB in items
    return False


def has_os_matrix(job):
    """Whether the job's `strategy:` has a `matrix:` with an `os` dimension,
    so that a `matrix.os == 'linux'` guard can be true."""
    lines = [l for l in job if is_structure(l)]
    if len(lines) < 2:
        return False
    column = indent_of(lines[1])
    for i, line in enumerate(lines):
        if re.fullmatch(r'\s*strategy:\s*(?:#.*)?', line) and indent_of(line) == column:
            matrix = None
            for child in lines[i + 1:]:
                if indent_of(child) <= column:
                    return False
                if matrix is None:
                    if re.fullmatch(r'\s+matrix:.*', child) and indent_of(child) == column + 2:
                        matrix = indent_of(child)
                elif indent_of(child) <= matrix:
                    return False
                elif re.match(r'\s*(?:-\s+)?os:', child):
                    return True
    return False


def workflow_refusals(name, text):
    """Why the workflow NAME chooses an engine other than the pin, if it does."""
    refusals = []
    problem = handoff_problem(text)
    for setting in OVERRIDES:
        for match in re.finditer(r'^\s+' + setting + r':(.*)$', text, re.M):
            value = expression(match[1])
            if setting == 'repro-build-pin' and value in HANDOFFS:
                job, lines = job_of(text, match.start(1))
                if problem:
                    refusals.append(f'{name} hands {HANDOFF} to repro-build-pin, but {problem}')
                elif not job_needs_handoff(lines):
                    refusals.append(f'{name}: job {job} hands {HANDOFF} to repro-build-pin '
                                    f'but does not need {HANDOFF_JOB}, so setup receives nothing')
                elif value != HANDOFF and not has_os_matrix(lines):
                    refusals.append(f'{name}: job {job} guards the hand-off to Linux legs '
                                    'but has no os matrix, so setup receives nothing')
                continue
            refusals.append(f'{name} overrides the pinned engine with {setting}:{match[1]}')
    bound = sorted(set(re.findall(r'github:metacraft-labs/reprobuild/([0-9a-f]{40})', text)))
    if bound:
        refusals.append(f'{name} names a literal Reprobuild revision: {bound}')
    return list(dict.fromkeys(refusals))


SELF_CHECK_HANDOFF = """\
jobs:
  engine_pin:
    outputs:
      rev: ${{ steps.resolve.outputs.rev }}
    steps:
      - name: resolve
        id: resolve
        run: |
          nix flake metadata --json github:metacraft-labs/metacraft-github-actions/dev > m.json
          commit="$(read-locked-rev m.json)"
          rev="$(nix eval --raw "github:metacraft-labs/metacraft-github-actions/$commit#pins.reprobuild.rev")"
          printf 'rev=%s\\n' "$rev" >> "$GITHUB_OUTPUT"
  build:
    needs: engine_pin
    strategy:
      matrix:
        os: [linux, macos]
    steps:
      - uses: metacraft-labs/metacraft-github-actions/setup-dev-env@dev
        with:
          repro-build-pin: ${{ matrix.os == 'linux' && needs.engine_pin.outputs.rev || '' }}
  other:
    needs:
      - engine_pin
    steps:
      - uses: metacraft-labs/metacraft-github-actions/setup-dev-env@dev
        with:
          repro-build-pin: ${{needs.engine_pin.outputs.rev}}  # the hand-off
"""
HANDOFF_LINE = "          repro-build-pin: ${{needs.engine_pin.outputs.rev}}  # the hand-off\n"
# Each sample must be refused: (what it does, the sample).
SELF_CHECK_REFUSED = (
    ('a literal revision', SELF_CHECK_HANDOFF.replace(
        HANDOFF_LINE, '          repro-build-pin: ' + 'a' * 40 + '\n')),
    ('another expression', SELF_CHECK_HANDOFF.replace(
        HANDOFF_LINE, '          repro-build-pin: ${{ vars.REPRO_PIN }}\n')),
    ('another job output', SELF_CHECK_HANDOFF.replace(
        HANDOFF_LINE, '          repro-build-pin: ${{ needs.other_pin.outputs.rev }}\n')),
    ('a release override', SELF_CHECK_HANDOFF.replace(
        HANDOFF_LINE, HANDOFF_LINE + '          repro-version: v0.2.6\n')),
    ('a literal engine flake', SELF_CHECK_HANDOFF.replace(
        HANDOFF_LINE, HANDOFF_LINE + '          repro-package: github:metacraft-labs/reprobuild/'
        + 'b' * 40 + '\n')),
    ('the hand-off with the pin read at dev', SELF_CHECK_HANDOFF.replace(
        '/$commit#pins.', '/dev#pins.')),
    ('the hand-off with dev never resolved', SELF_CHECK_HANDOFF.replace(
        'nix flake metadata --json', 'nix flake prefetch --json')),
    ('the hand-off from an output no resolving step writes', SELF_CHECK_HANDOFF.replace(
        'steps.resolve.outputs.rev', 'steps.elsewhere.outputs.rev')),
    ('the hand-off with no engine_pin job', SELF_CHECK_HANDOFF.replace(
        '  engine_pin:\n', '  pin_reader:\n')),
    ('the hand-off of the commit, not the pin', SELF_CHECK_HANDOFF.replace(
        '"$rev" >> "$GITHUB_OUTPUT"', '"$commit" >> "$GITHUB_OUTPUT"')),
    ('the hand-off with dev resolved only in a comment', SELF_CHECK_HANDOFF.replace(
        '          nix flake metadata', '          # nix flake metadata')),
    ('the hand-off in a job that does not need engine_pin', SELF_CHECK_HANDOFF.replace(
        '    needs: engine_pin\n    strategy:', '    strategy:')),
    ('the hand-off in a job whose needs list lacks engine_pin', SELF_CHECK_HANDOFF.replace(
        '      - engine_pin\n', '      - build\n')),
    ('the Linux-guarded hand-off in a matrix with no os dimension', SELF_CHECK_HANDOFF.replace(
        '        os: [linux, macos]\n', '        arch: [x64, arm64]\n')),
    ('the Linux-guarded hand-off in a job with no matrix', SELF_CHECK_HANDOFF.replace(
        HANDOFF_LINE, "          repro-build-pin: ${{ matrix.os == 'linux' && "
        "needs.engine_pin.outputs.rev || '' }}\n")),
)


def self_check():
    """Fails unless the reader accepts exactly the hand-off of the pin."""
    accepted = workflow_refusals('hand-off sample', SELF_CHECK_HANDOFF)
    assert not accepted, f'self-check: the hand-off sample was refused: {accepted}'
    for what, sample in SELF_CHECK_REFUSED:
        assert sample != SELF_CHECK_HANDOFF, f'self-check: the {what} sample is unchanged'
        assert workflow_refusals(what, sample), f'self-check: {what} was not refused'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def extract_engine_sources(source, revision, work):
    """Place the engine's `libs` and `flake.lock` for REVISION under WORK."""
    archive = subprocess.check_output(['git', '-C', str(source), 'archive',
                                        revision, 'libs', 'flake.lock'])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        # The archive is `git archive` output of a pinned, immutable
        # Reprobuild revision (not untrusted input). Interpreters whose
        # tarfile predates extraction filters (no `data_filter`) reject
        # the `filter` keyword, so pass it only where it exists.
        if hasattr(tarfile, 'data_filter'):
            tar.extractall(work, filter='data')
        else:
            tar.extractall(work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reprobuild', type=Path, default=ROOT.parent / 'reprobuild')
    parser.add_argument('--revision', help="the engine's Reprobuild commit (default: the pin's rev)")
    parser.add_argument('--pin', type=Path,
                        default=ROOT.parent / 'metacraft-github-actions/pins/reprobuild.json')
    parser.add_argument('--workflow', type=Path, action='append',
                        help='default: every workflow under .github/workflows')
    parser.add_argument('--nim', default='nim')
    args = parser.parse_args()
    self_check()
    paths = args.workflow or sorted((ROOT / '.github/workflows').glob('*.yml'))
    for path in paths:
        refusals = workflow_refusals(path.name, path.read_text())
        if refusals:
            raise AssertionError('; '.join(refusals))
    if args.revision:
        revision = args.revision
    elif args.pin.is_file():
        revision = json.loads(args.pin.read_text())['rev']
    else:
        raise AssertionError(f'no --revision and no pin file at {args.pin}')
    if not FULL_SHA.fullmatch(revision):
        raise AssertionError(f'the engine must be a full commit SHA: {revision!r}')
    revisions = [revision]
    committed = (ROOT / 'repro.lock').read_bytes()
    lock = tomllib.loads(committed.decode())['lock']
    expected = f"packages={len(lock['packages'])} deps={len(lock['deps'])}"
    failures = []
    for revision in revisions:
        with tempfile.TemporaryDirectory(prefix='adapters-ci-lock-reader-') as scratch:
            work = Path(scratch)
            extract_engine_sources(args.reprobuild, revision, work)
            (work / 'probe.nim').write_text(PROBE)
            (work / 'v2.lock').write_text(V2_CONTROL)
            (work / 'committed.lock').write_bytes(committed)
            paths = sorted((work / 'libs').glob('*/src'))
            command = [args.nim, 'c', '--hints:off', '--parallelBuild:2',
                        '-d:reproVendoredHash',
                        '--passC:-I' + str(work / 'libs/blake3/src/blake3/vendor'),
                        *('--path:' + str(p) for p in paths),
                        '--out:' + str(work / 'probe'), str(work / 'probe.nim')]
            print(f'Compiling exact CI reader {revision}', flush=True)
            run(*command, cwd=work)
            # A v2 positive control proves the probe and dependencies actually
            # work before attributing the shipping lock failure to its schema.
            control = subprocess.check_output([str(work / 'probe'), str(work / 'v2.lock')], text=True)
            assert control.strip() == 'packages=0 deps=0', control
            current = subprocess.run([str(work / 'probe'), str(work / 'committed.lock')],
                                      capture_output=True, text=True)
            if current.returncode or current.stdout.strip() != expected:
                failures.append(revision)
                print(f'FAIL {revision}: {current.stdout}{current.stderr}', flush=True)
                continue
            print(f'PASS {revision}: {expected}', flush=True)
    assert not failures, f'CI engines cannot read committed lock: {failures}'


if __name__ == '__main__':
    main()
