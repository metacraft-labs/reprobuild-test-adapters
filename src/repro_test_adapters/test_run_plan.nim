## The batch half of the ``TestRunner`` contract: declared test programs, a
## selection, and the run plan an adapter returns for them.
##
## Spec: reprobuild-pm ``spec/Reprobuild-Standard-Library.md`` §"``TestRunner``"
## and ``spec/Clispec-Library.md`` "Round 12", "The ``TestRunner`` adapter for
## ``ct test``". This package carries no engine dependency, so an adapter
## cannot build an engine action: ``runBatch`` returns a ``TestRunPlan`` -- a
## plain description of the one action that runs the selection -- and the
## stdlib's ``runTests`` lowers it into the build graph. Nothing here runs a
## process.

import std/[algorithm, strutils]

type
  TestProgramKind* = enum
    tpkTest2 = "test/2"  ## answers the ``test/2`` protocol: run per test
    tpkWhole = "whole"   ## no test protocol: the binary is one test

  TestProgram* = object
    ## One declared test program, as the recipe built it. Paths are relative
    ## to the package root.
    name*: string            ## e.g. ``"vm-unit"``
    binary*: string          ## the program's binary, a build output
    kind*: TestProgramKind
    backend*: string         ## ``"c"``, ``"js"``, ``"js-dom"``, ...
    launches*: seq[string]   ## outputs of its declared launch dependencies
    extraInputs*: seq[string]

  TestSelection* = object
    ## Every test (``names`` empty), or test names and ``<prefix>::*`` groups.
    names*: seq[string]

  TestRunPlan* = object
    ## The run action, described. ``runTests`` writes each of ``files`` with
    ## its own edge, then records one action that runs ``argv`` (``argv[0]``
    ## names the tool), declares ``inputs`` and ``outputs``, is ordered after
    ## the file edges and, when ``depfile`` is set, takes its runtime inputs
    ## from that depfile instead of being monitored.
    actionId*: string
    argv*: seq[string]
    files*: seq[tuple[path, content: string]]
    inputs*: seq[string]
    outputs*: seq[string]
    depfile*: string
    suppressMonitorShimSeed*: bool
    toolRefs*: seq[string]

  TestRunOptions* = object
    ## The run's variants, read by the stdlib and handed to ``runBatch``:
    ## the recorders a recorded run records each test under (``mcr``, ``rr``,
    ## ``lang``; the ``testRecorders`` variant), and what it keeps and gates
    ## (``recordKeep``: ``never``/``failed``/``always``; ``recordGate``:
    ## ``none``/``pass``). Empty recorders: an ordinary run.
    recorders*: seq[string]
    recordKeep*: string
    recordGate*: string

  PartitionMode* = enum
    pmSlice = "slice"   ## ``slice:<k>/<n>``
    pmHash = "hash"
    pmFile = "file"     ## an allow-list file

  RunBatchProc* = proc(programs: seq[TestProgram]; selection: TestSelection;
                       outRoot, actionId: string;
                       options: TestRunOptions): TestRunPlan {.gcsafe.}

proc allTests*(): TestSelection = TestSelection(names: @[])

proc selectOne*(name: string): TestSelection =
  ## ``runSingle``: ``runBatch`` with a one-name selection, so the two cannot
  ## disagree about anything but the selection.
  TestSelection(names: @[name])

proc isGroup*(name: string): bool =
  ## A group is a qualified prefix ending in ``::*``. Without it a name never
  ## selects a group.
  name.endsWith("::*")

proc validate*(plan: TestRunPlan) =
  doAssert plan.actionId.len > 0, "TestRunPlan.actionId is empty"
  doAssert plan.argv.len > 0 and plan.argv[0].len > 0,
    "TestRunPlan '" & plan.actionId & "' names no tool"
  for f in plan.files:
    doAssert f.path.len > 0,
      "TestRunPlan '" & plan.actionId & "' writes a file with no path"
  if plan.suppressMonitorShimSeed:
    doAssert plan.depfile.len > 0,
      "TestRunPlan '" & plan.actionId &
        "' suppresses the monitor seed of a monitored action"

proc programIds*(programs: openArray[TestProgram]): seq[string] =
  ## The programs' names, sorted: what an action id derived from a program set
  ## is built from, so the order the recipe listed them in does not matter.
  for p in programs: result.add p.name
  result.sort()

proc plainRun*(): TestRunOptions = TestRunOptions()

proc recordedRunSuffix*(options: TestRunOptions): string =
  ## ``.record-<recorders>`` for a recorded run, "" for a plain one: a
  ## recorded run's action id differs from the plain one's, so the two are
  ## cached apart and never replay each other.
  if options.recorders.len == 0: return ""
  ".record-" & options.recorders.join("-")
