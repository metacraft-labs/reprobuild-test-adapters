## Contract tests for the batch half of ``TestRunner``: the run plan, the
## selection helpers and the runner registry (reprobuild-pm
## spec/Reprobuild-Standard-Library.md §"``TestRunner``").

import std/unittest
import repro_test_adapters

proc planOf(programs: seq[TestProgram]; selection: TestSelection;
            outRoot, actionId: string;
            options: TestRunOptions): TestRunPlan {.gcsafe.} =
  TestRunPlan(actionId: actionId, argv: @["stub-tool", outRoot],
    files: @[(path: outRoot & "/request.json", content: $selection.names.len)],
    inputs: @[programs[0].binary], outputs: @[outRoot & "/results.json"],
    depfile: outRoot & "/run.d", suppressMonitorShimSeed: true,
    toolRefs: @["stub-tool"])

proc stubRunner(): TestRunner =
  result = newTestRunner(name = "stub-batch",
    run = proc(b: TestBinary; f: string): ExitCode = 0,
    list = proc(b: TestBinary): seq[TestCase] = @[],
    enumerate = proc(b: TestBinary): seq[QualifiedName] = @[])
  result.runBatch = planOf
  result.supportsPartition = proc(): set[PartitionMode] = {pmSlice}

suite "TestRunner run plans":
  test "the direct-binary fallback has no runBatch":
    let r = defaultTestRunner()
    check r.runBatch == nil
    check r.supportsPartition == nil

  test "a selection is every test, one name or a group":
    check allTests().names.len == 0
    check selectOne("vm-unit::mul").names == @["vm-unit::mul"]
    check isGroup("vm-unit::calc::*")
    check not isGroup("vm-unit::calc")

  test "a runner's runBatch returns the plan of one action":
    let r = stubRunner()
    let programs = @[TestProgram(name: "suite", binary: "build/test-bin/suite",
      kind: tpkWhole, backend: "c")]
    let plan = r.runBatch(programs, allTests(), "build/test-runs/x", "x",
      plainRun())
    validate(plan)
    check plan.argv[0] == "stub-tool"
    check plan.inputs == @["build/test-bin/suite"]
    check plan.files[0].path == "build/test-runs/x/request.json"
    check r.supportsPartition() == {pmSlice}

  test "a plan must name its action and its tool":
    expect AssertionDefect:
      validate(TestRunPlan(actionId: "", argv: @["t"]))
    expect AssertionDefect:
      validate(TestRunPlan(actionId: "a", argv: @[]))

  test "an unmonitored plan needs a depfile":
    expect AssertionDefect:
      validate(TestRunPlan(actionId: "a", argv: @["t"],
        suppressMonitorShimSeed: true))

  test "program ids do not depend on the order the recipe listed them in":
    check programIds([TestProgram(name: "b"), TestProgram(name: "a")]) ==
      @["a", "b"]

  test "runners are picked by name from the registry":
    check registeredTestRunner("stub-batch") == nil
    registerTestRunner("stub-batch", stubRunner)
    let r = registeredTestRunner("stub-batch")
    check r != nil
    check r.name == "stub-batch"
    check r.runBatch != nil
    check "stub-batch" in registeredTestRunners()
    # each lookup builds a fresh runner, so build contexts never share one
    check registeredTestRunner("stub-batch") != r

  test "direct is always the direct-binary fallback":
    let r = registeredTestRunner("direct")
    check r != nil
    check r.name == "default-test-runner"

  test "a recorded run's action id is the plain one's plus its recorders":
    check recordedRunSuffix(plainRun()) == ""
    check recordedRunSuffix(TestRunOptions(recorders: @["mcr", "rr"])) ==
      ".record-mcr-rr"
