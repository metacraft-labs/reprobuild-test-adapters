## M20 / OS-8, the half that is assertable without a daemon: this package
## is a SECOND DECLARER of ``ext_test_execution`` that shares the first
## declarer's constants rather than copying them, and its TAP adapter can
## fill every required column without inventing a value.
##
## Normative sources:
##
## * ``reprobuild-specs/RunQuota-Observation-Store.milestones.org`` §M20;
## * ``reprobuild-specs/RunQuota-Observation-Store.md`` §"Generic
##   test-execution extension", invariants OS-5 and OS-8.
##
## THE OTHER HALF IS IN REPROBUILD. Whether two runners' rows actually
## land in one table and are actually queried indistinguishably is a
## question about a running ``runquotad``, and it is asserted end-to-end
## in ``reprobuild/tests/integration/t_m20_second_runner_generic_layer.nim``.
## What is asserted HERE is what that test cannot see: that the triple this
## package declares is the shared one by CONSTRUCTION, so it cannot drift
## into agreement-by-coincidence.
##
## NO MOCKS. The subjects are the shipped modules and, for the literal
## scan, the shipped source file itself.

import std/[os, strutils, unittest]

import repro_test_adapters

when TestExecutionLadder is seq[string]:
  proc sameLadder(a, b: TestExecutionLadder): bool = a == b
else:
  # A ladder of data is steps of case objects, which have no ``==``; two
  # ladders are the same exactly when their canonical byte forms are.
  import runquota_ladder
  proc sameLadder(a, b: TestExecutionLadder): bool =
    encodeLadder(a) == encodeLadder(b)

# THE TAP ADAPTER'S SUBJECT IS A REAL PROCESS: this binary, re-invoked.
# With the variable below set it does not run its suites; it is a minimal
# TAP producer that reports the argument it was given as a case name and
# exits with a code that says whether it got one. Re-invoking the test
# binary keeps the fixture portable (no shell script, no second build edge).
const TapFixtureEnv = "REPRO_TEST_ADAPTERS_TAP_FIXTURE"
const
  FixtureExitNoFilter = 3
  FixtureExitFilter = 5
if existsEnv(TapFixtureEnv):
  echo "TAP version 13"
  echo "1..2"
  echo "ok 1 - alpha"
  # ``paramCount() == 1`` is the point: the filter arrives as ONE argument.
  echo "ok 2 - filter:" & (if paramCount() == 1: paramStr(1) else: "none")
  quit(if paramCount() == 0: FixtureExitNoFilter else: FixtureExitFilter)

template withTapFixture(body: untyped) =
  putEnv(TapFixtureEnv, "1")
  try:
    body
  finally:
    delEnv(TapFixtureEnv)

const ObservationsSource =
  currentSourcePath().parentDir.parentDir /
    "src" / "repro_test_adapters" / "generic_test_observations.nim"

suite "M20 the generic declaration is shared, not copied":

  test "the declaration is the shared triple":
    let declaration = testExecutionDeclaration()
    check declaration.extensionId == TestExecutionExtensionId
    check declaration.owner == TestExecutionExtensionOwner
    check declaration.schemaVersion == TestExecutionSchemaVersion
    check sameLadder(declaration.steps, testExecutionMigrations())
    # THE LADDER MUST REACH THE DECLARED VERSION or RunQuota refuses the
    # declaration outright and every row this package produces is lost
    # with nothing to say so.
    check declaration.steps.len == int(declaration.schemaVersion)
    # A consumer built before the field was named ``steps`` reads the same
    # ladder under its former name.
    check sameLadder(declaration.migrations, declaration.steps)
    # The comparison can fail: an empty ladder is not this one.
    check not sameLadder(declaration.steps, default(TestExecutionLadder))

  test "this package spells no part of the triple itself":
    # THE ASSERTION EQUALITY CANNOT MAKE. Comparing two constants proves
    # they are equal TODAY; it says nothing about whether they are one
    # constant or two that will drift. RunQuota cannot help: ``owner`` is
    # written at first registration and never compared again, so a drifted
    # owner is accepted in silence, and a drifted id creates a second
    # table that no query joins. So the property asserted is the one that
    # forecloses the drift — the value appears in this repository only as
    # an IMPORT.
    #
    # Read from the shipped source rather than restated, so a future edit
    # that reintroduces a literal is caught by this test rather than by a
    # reader of the diff.
    check fileExists(ObservationsSource)
    let source = readFile(ObservationsSource)
    # Non-vacuity first: the file this scan reads is the file that builds
    # the declaration. If the path were wrong the scan below would pass
    # against an empty string.
    check "testExecutionDeclaration" in source
    check "extensionId: TestExecutionExtensionId" in source
    for forbidden in ["\"" & TestExecutionExtensionId & "\"",
                      "\"" & TestExecutionExtensionOwner & "\"",
                      "\"ext_" & TestExecutionExtensionId & "\""]:
      checkpoint("forbidden literal " & forbidden)
      check forbidden notin source

  test "the row is positionally consistent with the column list":
    # A COLUMN LIST AND A VALUE LIST OF DIFFERENT LENGTHS IS A SILENT
    # LOSS: the row write is one buffered frame with no reply, so the
    # store's rejection reaches nobody.
    let outcome = TestOutcome(testId: "alpha", attempt: 1, status: tsPass)
    check testExecutionRow(outcome).len == testExecutionRowColumns().len
    check testExecutionRowColumns() == testExecutionColumns()

  test "every required column is filled and nothing else has to be":
    # THE M20 GATE CLAUSE, in the form this package can assert: "no
    # CodeTracer-specific column is required to record a test outcome".
    # The outcome below carries NOTHING but the three universal facts.
    let bare = TestOutcome(testId: "alpha", attempt: 1, status: tsPass)
    check bare.recordable()
    let columns = testExecutionRowColumns()
    let values = testExecutionRow(bare)
    for required in testExecutionRequiredColumns():
      let idx = columns.find(required)
      checkpoint("required column " & required)
      check idx >= 0
      check values[idx].kind != ockNull
    # And the converse control: everything that is NOT required really is
    # absent here, so the check above is not passing because the bare
    # outcome happens to fill the whole row.
    var optionalNulls = 0
    for i, name in columns:
      if name notin testExecutionRequiredColumns() and
          values[i].kind == ockNull:
        inc optionalNulls
    check optionalNulls == columns.len - testExecutionRequiredColumns().len

  test "an absent figure is NULL and never zero or empty":
    # §"executions": "A figure the writer was not given MUST be stored as
    # NULL, never as zero. Zero is a measurement."
    let outcome = TestOutcome(testId: "alpha", attempt: 1, status: tsPass)
    let columns = testExecutionRowColumns()
    let values = testExecutionRow(outcome)
    for name in ["suite", "duration_ms", "stdout_len", "stderr_len",
                 "retry_of", "error_message", "skip_reason"]:
      checkpoint("column " & name)
      check values[columns.find(name)].kind == ockNull
    # Positive control on the same columns: a figure the writer WAS given
    # is an integer, so the NULLs above are the absence and not the
    # encoding.
    var known = outcome
    known.durationMs = 0
    known.durationKnown = true
    known.suite = "s"
    let knownValues = testExecutionRow(known)
    check knownValues[columns.find("duration_ms")].kind == ockInt
    check knownValues[columns.find("duration_ms")].number == 0
    check knownValues[columns.find("suite")].kind == ockText

  test "every given figure lands in its own column, unaltered":
    # Every field distinct, so a value written into its neighbour's column
    # (or replaced by a constant) shows up as a mismatch by name.
    let outcome = TestOutcome(testId: "case-id", suite: "suite-name",
      status: tsFail, durationMs: 12, durationKnown: true, attempt: 2,
      retryOf: "earlier-run", errorMessage: "boom", skipReason: "why-skipped",
      stdoutLen: 7, stdoutKnown: true, stderrLen: 9, stderrKnown: true)
    let columns = testExecutionRowColumns()
    let values = testExecutionRow(outcome)
    template cell(name: string): ObservationCell = values[columns.find(name)]
    for (name, text) in [("test_id", "case-id"), ("suite", "suite-name"),
                         ("status", "fail"), ("retry_of", "earlier-run"),
                         ("error_message", "boom"),
                         ("skip_reason", "why-skipped")]:
      checkpoint("text column " & name)
      check cell(name).kind == ockText
      check cell(name).text == text
    for (name, number) in [("duration_ms", 12'i64), ("attempt", 2'i64),
                           ("stdout_len", 7'i64), ("stderr_len", 9'i64)]:
      checkpoint("int column " & name)
      check cell(name).kind == ockInt
      check cell(name).number == number

  test "each output size is known or absent on its own":
    # A runner that captured only stdout knows stdout's size and NOT
    # stderr's; the unknown one stays NULL whatever the other says.
    let columns = testExecutionRowColumns()
    let onlyStdout = TestOutcome(testId: "a", attempt: 1, status: tsPass,
      stdoutLen: 4, stdoutKnown: true)
    var values = testExecutionRow(onlyStdout)
    check values[columns.find("stdout_len")].kind == ockInt
    check values[columns.find("stderr_len")].kind == ockNull
    let onlyStderr = TestOutcome(testId: "a", attempt: 1, status: tsPass,
      stderrLen: 4, stderrKnown: true)
    values = testExecutionRow(onlyStderr)
    check values[columns.find("stdout_len")].kind == ockNull
    check values[columns.find("stderr_len")].kind == ockInt
    check values[columns.find("stderr_len")].number == 4

  test "an outcome missing a required fact is not recordable":
    # The converse of the gate above: ``recordable`` answers false when a
    # not-null column could not be filled, so the host does not send a row
    # the store will refuse in silence.
    check not TestOutcome(testId: "", attempt: 1, status: tsPass).recordable()
    check not TestOutcome(testId: "a", attempt: 0, status: tsPass).recordable()
    check not TestOutcome(testId: "", attempt: 0, status: tsPass).recordable()
    # A retry is a later attempt, and still recordable.
    check TestOutcome(testId: "a", attempt: 2, status: tsFail).recordable()

  test "the former field name reads the declaration's own ladder":
    # ``migrations`` is the same field under its old name, not a second
    # copy of the shared ladder: a declaration whose steps were replaced
    # answers with the replacement.
    var declaration = testExecutionDeclaration()
    declaration.steps = default(TestExecutionLadder)
    check declaration.migrations.len == 0
    check sameLadder(declaration.migrations, declaration.steps)

suite "M20 the TAP adapter is a runner of this package's own contract":

  test "tapTestRunner is a complete, named, non-CodeTracer runner":
    let runner = tapTestRunner()
    runner.validate()
    check runner.name == TapRunnerName
    check "codetracer" notin runner.name
    check runner.name != defaultTestRunner().name

  test "TAP results map onto the generic vocabulary":
    let run = parseTap("""
TAP version 13
1..5
ok 1 - alpha
not ok 2 - beta
  ---
  message: 'expected 1 to equal 2'
  duration_ms: 12
  ...
ok 3 - gamma # SKIP no fixture on this platform
not ok 4 - delta # TODO not implemented yet
ok 5 - epsilon # TODO already fixed
""")
    check run.planned == 5
    check run.outcomes.len == 5
    check run.outcomes[0].testId == "alpha"
    check run.outcomes[0].status == tsPass
    check run.outcomes[1].status == tsFail
    check run.outcomes[1].errorMessage == "expected 1 to equal 2"
    check run.outcomes[1].durationKnown
    check run.outcomes[1].durationMs == 12
    check run.outcomes[2].status == tsSkip
    check run.outcomes[2].skipReason == "no fixture on this platform"
    # A FAILING TODO IS AN EXPECTED FAILURE AND A PASSING ONE IS AN
    # UNEXPECTED PASS. Both directions, because collapsing them to "pass"
    # hides the stale TODO, which is the one worth reading.
    check run.outcomes[3].status == tsXfail
    check run.outcomes[4].status == tsXpass
    # TAP HAS NO SUITE, so every row leaves it absent rather than "".
    for outcome in run.outcomes:
      check outcome.suite.len == 0
      check outcome.attempt == 1
      check outcome.recordable()
      # AND NO PER-CASE OUTPUT SIZES. Unknown, not zero.
      check not outcome.stdoutKnown
      check not outcome.stderrKnown

  test "a producer that dies mid-plan does not report its unrun cases as passes":
    # THE FIXTURE A WELL-BEHAVED PRODUCER CANNOT MAKE. Cases 3 and 4 were
    # planned and never reported; an absent row and a passing row are
    # indistinguishable to every later query, so the runner records what
    # it observed — that they never reported.
    let run = parseTap("""
TAP version 13
1..4
ok 1 - alpha
not ok 2 - beta
Bail out! database unreachable
""")
    check run.bailedOut
    check run.outcomes.len == 4
    check run.outcomes[2].status == tsTimeout
    check run.outcomes[3].status == tsTimeout
    check run.outcomes[2].errorMessage.len > 0
    for outcome in run.outcomes:
      check outcome.recordable()

  test "an escaped hash is not a directive":
    # The description ``handles \# in input`` is a name, not a skip. The
    # naive split turns it into one, and the resulting row claims a case
    # was skipped for a reason nobody wrote.
    let run = parseTap("ok 1 - handles \\# in input\n")
    check run.outcomes.len == 1
    check run.outcomes[0].status == tsPass
    check run.outcomes[0].testId == "handles \\# in input"

  test "a description-less result still gets a test_id":
    # ``test_id`` is ``not null``; a row without one is refused and the
    # refusal reaches nobody.
    let run = parseTap("1..2\nok 1\nnot ok 2\n")
    check run.outcomes.len == 2
    for outcome in run.outcomes:
      check outcome.testId.len > 0
      check outcome.recordable()
    check run.outcomes[0].testId != run.outcomes[1].testId

  test "non-TAP noise is ignored rather than parsed as results":
    let run = parseTap("""
# a comment
some tool wrote this line
TAP version 13
1..1
ok 1 - alpha
""")
    check run.outcomes.len == 1
    check run.outcomes[0].testId == "alpha"

  test "a directive's case is named without the directive":
    let run = parseTap("""
ok 1 - gamma # SKIP no fixture
not ok 2 - delta # TODO later
""")
    check run.outcomes.len == 2
    check run.outcomes[0].testId == "gamma"
    check run.outcomes[1].testId == "delta"

  test "directives are recognised in any letter case":
    # TAP 13: the directive keywords are case-insensitive.
    let run = parseTap("""
ok 1 - alpha # skip no fixture
not ok 2 - beta # todo later
ok 3 - gamma # Skip
""")
    check run.outcomes.len == 3
    check run.outcomes[0].status == tsSkip
    check run.outcomes[0].skipReason == "no fixture"
    check run.outcomes[1].status == tsXfail
    check run.outcomes[2].status == tsSkip

  test "a directive with no reason, and a reason with extra spacing":
    let run = parseTap("""
ok 1 - alpha # SKIP
ok 2 - beta # SKIP   spaced reason
""")
    check run.outcomes.len == 2
    check run.outcomes[0].status == tsSkip
    check run.outcomes[0].skipReason == ""
    check run.outcomes[1].status == tsSkip
    check run.outcomes[1].skipReason == "spaced reason"

  test "a stream without a plan reports no plan and fills no gaps":
    let text = "ok 1 - alpha\nnot ok 2 - beta\n"
    let run = parseTap(text)
    check run.planned == -1
    check run.outcomes.len == 2
    check run.outputBytes == text.len

  test "a skip-all plan with a reason is still a plan":
    # TAP 13: ``1..0 # reason`` declares that every case was skipped.
    let run = parseTap("1..0 # SKIP no network\n")
    check run.planned == 0
    check run.outcomes.len == 0

  test "a fractional duration_ms is kept, truncated to milliseconds":
    # node:test and other producers emit ``duration_ms`` as a decimal.
    let run = parseTap("""
ok 1 - alpha
  ---
  duration_ms: 12.7
  ...
""")
    check run.outcomes.len == 1
    check run.outcomes[0].durationKnown
    check run.outcomes[0].durationMs == 12

  test "multi-digit test numbers are not part of the name":
    let run = parseTap("ok 10 - alpha\nok 205 - beta\n")
    check run.outcomes.len == 2
    check run.outcomes[0].testId == "alpha"
    check run.outcomes[1].testId == "beta"

  test "an unreached case says why the producer stopped":
    # A bail-out and a silent exit are different facts about the run, and
    # the recorded reason must not swap them.
    let bailed = parseTap("1..2\nok 1 - a\nBail out! no database\n")
    let exited = parseTap("1..2\nok 1 - a\n")
    check bailed.outcomes.len == 2
    check exited.outcomes.len == 2
    let bailedReason = bailed.outcomes[1].errorMessage
    let exitedReason = exited.outcomes[1].errorMessage
    check "bail" in bailedReason.toLowerAscii()
    check "bail" notin exitedReason.toLowerAscii()
    check exitedReason.len > 0

  test "an unreached case keeps the identity it has when it is reported":
    # Case 2 of a producer that died before reporting it, and case 2 of a
    # run where it reported without a description, are the same case: its
    # history must join across the two runs, so both get one test_id.
    let died = parseTap("1..2\nok 1\n")
    let reported = parseTap("1..2\nok 1\nok 2\n")
    check died.outcomes.len == 2
    check reported.outcomes.len == 2
    check died.outcomes[0].testId == reported.outcomes[0].testId
    check died.outcomes[1].testId == reported.outcomes[1].testId
    check died.outcomes[0].testId != died.outcomes[1].testId

suite "M20 the TAP adapter runs a real producer":

  test "runTapBinary executes the producer and parses what it said":
    withTapFixture:
      let run = runTapBinary(TestBinary(path: getAppFilename()), "")
      check run.exitCode == FixtureExitNoFilter
      check run.planned == 2
      check run.outputBytes > 0
      check run.outcomes.len == 2
      check run.outcomes[0].testId == "alpha"
      check run.outcomes[1].testId == "filter:none"
      for outcome in run.outcomes:
        check outcome.status == tsPass
        check outcome.recordable()

  test "a filter reaches the producer as one argument":
    withTapFixture:
      let run = runTapBinary(TestBinary(path: getAppFilename()), "only beta")
      check run.exitCode == FixtureExitFilter
      check run.outcomes.len == 2
      check run.outcomes[1].testId == "filter:only beta"

  test "a producer path containing a space runs":
    let dir = getTempDir() / ("repro tap fixture " & $getCurrentProcessId())
    createDir(dir)
    try:
      let copy = dir / extractFilename(getAppFilename())
      copyFileWithPermissions(getAppFilename(), copy)
      withTapFixture:
        let run = runTapBinary(TestBinary(path: copy), "")
        check run.exitCode == FixtureExitNoFilter
        check run.outcomes.len == 2
        check run.outcomes[0].testId == "alpha"
    finally:
      removeDir(dir)

  test "an empty path is a failed run with no plan and no outcomes":
    let run = runTapBinary(TestBinary(path: ""), "")
    check run.exitCode == -1
    check run.planned == -1
    check run.outcomes.len == 0

  test "the vtable runs, lists and enumerates through the producer":
    let runner = tapTestRunner()
    let binary = TestBinary(path: getAppFilename())
    withTapFixture:
      check runner.run(binary, "") == FixtureExitNoFilter
      check runner.run(binary, "beta") == FixtureExitFilter
      # Listing runs the producer UNFILTERED: it reports every case.
      let listed = runner.list(binary)
      check listed.len == 2
      check listed[0].qualifiedName == "alpha"
      check listed[1].qualifiedName == "filter:none"
      for entry in listed:
        check entry.displayName == entry.qualifiedName
      check runner.enumerate(binary) == @["alpha", "filter:none"]
