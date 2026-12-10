## Contract tests for the ``TestRunner`` shared types.
##
## These exercise the builder/validator and the std-only default runner so
## that the dependency-free guarantee (and the vtable completeness checks the
## reprobuild engine relies on when wiring the slot) stay intact.

import std/[os, unittest]
import repro_test_adapters

# THE DEFAULT RUNNER'S SUBJECT IS A REAL BINARY: this one. When the variable
# below is set the binary does not run its suites; it answers like a minimal
# test binary instead, exiting with a code that tells the caller whether it
# was handed an argument. Re-invoking the test binary itself keeps the
# fixture portable (no shell script, no second build edge).
const DirectFixtureEnv = "REPRO_TEST_ADAPTERS_DIRECT_FIXTURE"
const
  FixtureExitNoFilter = 3
  FixtureExitFilter = 5
  FixtureExitWrongFilter = 9
if existsEnv(DirectFixtureEnv):
  if paramCount() == 0:
    quit(FixtureExitNoFilter)
  elif paramCount() == 1 and paramStr(1) == "only-this":
    quit(FixtureExitFilter)
  else:
    quit(FixtureExitWrongFilter)

proc runAsFixture(r: TestRunner; filter: string): ExitCode =
  putEnv(DirectFixtureEnv, "1")
  try:
    result = r.run(TestBinary(path: getAppFilename()), filter)
  finally:
    delEnv(DirectFixtureEnv)

suite "TestRunner contract":
  test "newTestRunner populates every vtable field":
    let r = newTestRunner(
      name = "unit",
      run = proc(b: TestBinary; f: string): ExitCode = 0,
      list = proc(b: TestBinary): seq[TestCase] = @[],
      enumerate = proc(b: TestBinary): seq[QualifiedName] = @[])
    check r.name == "unit"
    check r.run != nil
    check r.list != nil
    check r.enumerate != nil
    # A fully-populated runner must pass validation.
    r.validate()

  test "validate rejects a nil runner":
    var r: TestRunner = nil
    expect AssertionDefect:
      r.validate()

  test "validate rejects an empty identity":
    let r = TestRunner(
      name: "",
      run: proc(b: TestBinary; f: string): ExitCode = 0,
      list: proc(b: TestBinary): seq[TestCase] = @[],
      enumerate: proc(b: TestBinary): seq[QualifiedName] = @[])
    expect AssertionDefect:
      r.validate()

  test "validate rejects an incomplete vtable":
    let r = TestRunner(name: "partial")  # run/list/enumerate left nil
    expect AssertionDefect:
      r.validate()

  test "validate rejects each missing vtable field on its own":
    # One nil field at a time: a runner missing only ``enumerate`` is as
    # incomplete as one missing all three, and must not slip through
    # because the other two are present.
    let run = proc(b: TestBinary; f: string): ExitCode = 0
    let list = proc(b: TestBinary): seq[TestCase] = @[]
    let enumerate = proc(b: TestBinary): seq[QualifiedName] = @[]
    let noRun = TestRunner(name: "no-run", list: list, enumerate: enumerate)
    let noList = TestRunner(name: "no-list", run: run, enumerate: enumerate)
    let noEnumerate = TestRunner(name: "no-enumerate", run: run, list: list)
    for r in [noRun, noList, noEnumerate]:
      checkpoint("runner " & r.name)
      expect AssertionDefect:
        r.validate()

suite "default direct-binary runner":
  test "defaultTestRunner is a complete, named runner":
    let r = defaultTestRunner()
    check r.name == "default-test-runner"
    r.validate()

  test "list/enumerate synthesise the binary basename":
    let r = defaultTestRunner()
    let bin = TestBinary(path: "/tmp/some" / "suite_binary")
    let listed = r.list(bin)
    check listed.len == 1
    check listed[0].qualifiedName == "suite_binary"
    check listed[0].displayName == "suite_binary"
    check r.enumerate(bin) == @["suite_binary"]

  test "run forwards the binary's own exit code":
    # Not merely zero / non-zero: the default runner forwards the code
    # verbatim, so a caller can tell one failure mode from another.
    check defaultTestRunner().runAsFixture("") == FixtureExitNoFilter

  test "a non-empty filter reaches the binary as its argument":
    check defaultTestRunner().runAsFixture("only-this") == FixtureExitFilter

  test "empty path yields empty enumeration and a failure exit code":
    let r = defaultTestRunner()
    let empty = TestBinary(path: "")
    check r.list(empty).len == 0
    check r.enumerate(empty).len == 0
    check r.run(empty, "") == -1
