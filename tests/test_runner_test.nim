## Contract tests for the ``TestRunner`` shared types.
##
## These exercise the builder/validator and the std-only default runner so
## that the dependency-free guarantee (and the vtable completeness checks the
## reprobuild engine relies on when wiring the slot) stay intact.
##
## The default runner's ``run`` is checked against a real process: a copy of
## this test binary, started in stub mode (below), records the arguments it
## receives, so a check compares them with the filter byte for byte.

import std/[os, strutils, tempfiles, unittest]
import repro_test_adapters
when defined(posix):
  import std/posix

const stubName = "argv-stub"

# Stub mode. A copy of this test binary named ``stubName`` (see ``newStub``)
# is not the test suite but the test binary ``defaultTestRunner().run``
# starts: it writes every argument it received to ``argv`` beside itself,
# each followed by a NUL byte (no argument can contain one), and exits with
# the code in ``exit-code`` beside itself. Optional files beside it add
# behaviour: ``stdout-bytes`` (write that many bytes to standard output),
# and on POSIX ``signal-parent`` (send SIGUSR1 to the parent while it
# waits) and ``kill-self`` (end by SIGTERM). It runs before the first
# suite, so unittest never reads those arguments as test filters. The
# copy's own name selects the mode, not its environment, so a stub never
# starts the suite again whatever environment the runner gives it.
if getAppFilename().splitFile.name == stubName:
  let here = getAppDir()
  var recorded = ""
  for arg in commandLineParams():
    recorded.add arg
    recorded.add '\0'
  writeFile(here / "argv", recorded)
  if fileExists(here / "stdout-bytes"):
    stdout.write repeat('.', parseInt(readFile(here / "stdout-bytes").strip()))
    flushFile(stdout)
  when defined(posix):
    if fileExists(here / "signal-parent"):
      sleep(100)
      discard posix.kill(getppid(), SIGUSR1)
      sleep(200)
    if fileExists(here / "kill-self"):
      discard posix.kill(getpid(), SIGTERM)
      sleep(10_000)
  quit(parseInt(readFile(here / "exit-code").strip()))

type StubRun = object
  code: ExitCode     ## what ``run`` returned
  started: bool      ## the stub ran and wrote its record
  args: seq[string]  ## the arguments the stub received, in order

proc newStub(dir: string; exitCode = 0): string =
  ## Copies this test binary into ``dir`` as a stub that exits with
  ## ``exitCode``, and returns the copy's path.
  createDir(dir)
  result = dir / addFileExt(stubName, ExeExt)
  copyFileWithPermissions(getAppFilename(), result)
  writeFile(dir / "exit-code", $exitCode)

proc runStub(stub, filter: string): StubRun =
  ## Runs ``stub`` through the default runner with ``filter`` and reads back
  ## the arguments it received.
  let argvFile = stub.parentDir / "argv"
  removeFile(argvFile)
  result.code = defaultTestRunner().run(TestBinary(path: stub), filter)
  if fileExists(argvFile):
    result.started = true
    let raw = readFile(argvFile)
    if raw.len > 0:
      result.args = raw[0 ..< raw.high].split('\0')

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
    check r.enumerate(bin) == @["suite_binary"]

  test "empty path yields empty enumeration and a failure exit code":
    let r = defaultTestRunner()
    let empty = TestBinary(path: "")
    check r.list(empty).len == 0
    check r.enumerate(empty).len == 0
    check r.run(empty, "") == -1

suite "default runner starts the binary without a shell":
  # Each case starts a stub copy of this test binary through the default
  # runner and compares what the stub received with what was passed. The
  # stubs run from a temporary directory, so that directory must allow
  # execution (point TMPDIR elsewhere where /tmp is mounted noexec).
  var scratch = ""
  var stub = ""

  setup:
    scratch = createTempDir("repro_test_adapters_", "")
    stub = newStub(scratch)

  teardown:
    # Best effort: on Windows the image of a stub that has just exited can
    # stay locked for a moment, and a leftover temporary directory is
    # harmless.
    try:
      removeDir(scratch)
    except OSError:
      discard

  test "a plain filter reaches the binary as one argument":
    let r = runStub(stub, "suite::case")
    check r.code == 0
    check r.started
    check r.args == @["suite::case"]

  test "an empty filter passes no argument":
    let r = runStub(stub, "")
    check r.code == 0
    check r.started
    check r.args.len == 0

  test "shell syntax in a filter reaches the binary and runs nothing":
    # Under a shell, each of these would create ``marker``.
    let marker = scratch / "marker"
    let m = quoteShell(marker)
    for filter in ["x; touch " & m, "x $(touch " & m & ")",
                   "x `touch " & m & "`", "x && touch " & m,
                   "x | touch " & m, "x > " & m, "x\ntouch " & m]:
      checkpoint "filter: " & filter
      removeFile(marker)
      let r = runStub(stub, filter)
      check r.code == 0
      check r.args == @[filter]
      check not fileExists(marker)

  test "spaces, quotes and other shell characters reach the binary unchanged":
    for filter in ["two words", " ", "  padded  ", "tab\tseparated", "*",
                   "[a-z]*", "~", "$HOME", "${PATH}", "%PATH%",
                   "'single quoted'", "\"double quoted\"", "back\\slash\\",
                   "a\\ b", "#not a comment", "!", "-k",
                   "--run=suite::case with spaces", "^&|<>()", "ünïcödé ✓"]:
      checkpoint "filter: " & filter
      let r = runStub(stub, filter)
      check r.code == 0
      check r.args == @[filter]

  test "the binary's own exit code is returned, whatever the filter says":
    let failing = newStub(scratch / "failing", exitCode = 3)
    let r = runStub(failing, "x; exit 0")
    check r.code == 3
    check r.args == @["x; exit 0"]

  test "a binary path with spaces runs that binary":
    let spaced = newStub(scratch / "dir with spaces")
    let r = runStub(spaced, "case")
    check r.code == 0
    check r.args == @["case"]

  test "a binary that cannot be started yields -1":
    let missing = TestBinary(path: scratch / "missing-test-binary")
    check defaultTestRunner().run(missing, "case") == -1

  test "a filter containing a NUL byte yields -1 and starts nothing":
    for filter in ["a\0b", "\0", "case\0"]:
      checkpoint "filter: " & escape(filter)
      let r = runStub(stub, filter)
      check r.code == -1
      check not r.started

  test "the binary writes to this process's standard output":
    # 1 MiB is far more than a pipe buffer holds, so a runner that read the
    # binary's output through a pipe without draining it would never return.
    const size = 1 shl 20
    let big = newStub(scratch / "big-output", exitCode = 4)
    writeFile(big.parentDir / "stdout-bytes", $size)
    let captured = scratch / "captured-stdout"
    var r: StubRun
    when defined(posix):
      # Point this process's standard output at a file for the duration of
      # the run, so the bytes land there and not in the test log.
      flushFile(stdout)
      let saved = dup(STDOUT_FILENO)
      let sink = posix.open(captured.cstring, O_WRONLY or O_CREAT or O_TRUNC,
                            Mode(0o600))
      doAssert saved >= 0 and sink >= 0
      doAssert dup2(sink, STDOUT_FILENO) >= 0
      discard posix.close(sink)
      try:
        r = runStub(big, "")
      finally:
        flushFile(stdout)
        discard dup2(saved, STDOUT_FILENO)
        discard posix.close(saved)
      check getFileSize(captured) == size
    else:
      r = runStub(big, "")
    check r.code == 4
    check r.started

  when defined(posix):
    test "a name without a slash is looked up on PATH":
      let oldPath = getEnv("PATH")
      putEnv("PATH", stub.parentDir & $PathSep & oldPath)
      try:
        let r = defaultTestRunner().run(TestBinary(path: stubName), "case")
        check r == 0
        check readFile(stub.parentDir / "argv") == "case\0"
      finally:
        putEnv("PATH", oldPath)

    test "a binary ended by a signal yields 128 plus the signal number":
      let killed = newStub(scratch / "killed")
      writeFile(killed.parentDir / "kill-self", "")
      let r = runStub(killed, "")
      check r.started
      check r.code == 128 + SIGTERM.int

    test "an interrupted wait still returns the binary's exit code":
      # A handler installed without SA_RESTART makes a blocking wait return
      # early when the signal arrives; the stub sends that signal to this
      # process while the runner waits for it.
      var signalled {.global.} = false
      proc onSignal(sig: cint) {.noconv.} =
        signalled = true
      var action, previous: Sigaction
      action.sa_handler = onSignal
      discard sigemptyset(action.sa_mask)
      action.sa_flags = 0
      doAssert sigaction(SIGUSR1, action, previous) == 0
      try:
        let interrupted = newStub(scratch / "interrupted", exitCode = 5)
        writeFile(interrupted.parentDir / "signal-parent", "")
        let r = runStub(interrupted, "case")
        check signalled
        check r.code == 5
        check r.args == @["case"]
      finally:
        discard sigaction(SIGUSR1, previous, action)
