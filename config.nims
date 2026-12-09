import std/[os, strutils]

# ``repro_test_adapters`` has exactly ONE dependency beyond the Nim standard
# library, and it is deliberate: ``ct_test_interface`` — reprobuild's leaf
# contract package that declares the ``ext_test_execution`` registry triple,
# its DDL ladder and its column list.
#
# WHY AN EDGE RATHER THAN A COPY. RunQuota-Observation-Store §"Domain
# Extensions" registers ONE generic test extension for every runner. Two
# runners that spell the ``extension_id`` / ``owner`` / ``schema_version``
# triple separately will eventually spell it differently, and RunQuota cannot
# tell them apart: ``declareExtension`` writes ``owner`` at FIRST registration
# and never compares it again, so a drifted owner is accepted in silence and a
# drifted id simply creates a second table that no query joins. A copied
# constant is therefore a defect with no detector. The edge removes the
# possibility instead of testing for it.
#
# WHY THIS EDGE DOES NOT REINSTATE THE CYCLE THE README DESCRIBES.
# ``ct_test_interface`` is not the reprobuild ENGINE: its whole content is
# import-free data (identifiers, DDL text, column names) and its ``.nimble``
# requires nothing but Nim. The cycle the package exists to avoid is
# ``adapter -> engine -> adapter``; ``adapter -> leaf-contract`` closes no
# loop. What it DOES cost is stated plainly in the README: this repository's
# own test suite now needs a ``reprobuild`` checkout beside it.
#
# Resolution mirrors reprobuild's own sibling-resolution convention:
# an explicit env value first, then a sibling checkout.
let adaptersRoot = currentSourcePath().parentDir()

let reprobuildRoot = block:
  let fromEnv = getEnv("REPROBUILD_SRC")
  if fromEnv.len > 0:
    fromEnv
  else:
    adaptersRoot / ".." / "reprobuild"

let ctTestInterfaceSrc = reprobuildRoot / "libs" / "ct_test_interface" / "src"
if dirExists(ctTestInterfaceSrc):
  switch("path", ctTestInterfaceSrc)

# A ``ct_test_interface`` that declares its extension ladders as data imports
# RunQuota's ``runquota_ladder``: a standard-library-only package of the
# ladder types and the composer, so this leaf stays free of RunQuota's
# protocol and transport. Found like reprobuild: ``$RUNQUOTA_SRC``, else the
# sibling checkout. An older ``ct_test_interface`` imports nothing from it, so
# the path is added only when the package is there.
let runquotaRoot = block:
  let fromEnv = getEnv("RUNQUOTA_SRC")
  if fromEnv.len > 0:
    fromEnv
  else:
    adaptersRoot / ".." / "runquota"

let runquotaLadderSrc = runquotaRoot / "libs" / "runquota_ladder" / "src"
if dirExists(runquotaLadderSrc):
  switch("path", runquotaLadderSrc)

switch("path", adaptersRoot / "src")

## Worktree-local nimcache: every Nim compile inside this checkout keeps its
## intermediate files (its nimcache) INSIDE this checkout.
##
## WHY.  Nim's default nimcache is `$XDG_CACHE_HOME/nim/<project>_d` (`_r` for
## -d:release; `%USERPROFILE%\nimcache\<project>_d` on Windows).  It is keyed by
## the project NAME only, and the generated file names inside it do not depend
## on the checkout path either.  So two worktrees or clones of this repository
## that build the same project at the same time write, compile and link each
## other's intermediate files.  Measured on 2026-09-26 in a sibling repository:
## ten concurrent builds of two worktrees that differed in a few places gave
## four correct binaries, two that exited 0 with the OTHER worktree's code
## linked in (one of them a mix of both), two compile failures on
## half-rewritten generated C and two link failures.
##
## WHAT.  `<checkout>/.nimcache/<directory of the main module, relative to the
## checkout>/<module name><suffix>`, where the suffix is Nim's own: `_check`
## for `nim check`, `_r` for -d:release or -d:danger, `_d` otherwise.  The
## directory is part of the key, so same-named modules in different directories
## no longer share a cache either.  Only the intermediates move; build outputs
## stay where they were.  An explicit `--nimcache:` on the command line still
## wins, because Nim applies the command line again after the config files.
## `nim js` and project-less invocations are left alone.
##
## HOW IT IS PICKED UP.  Nim runs the `config.nims` of every PARENT directory of
## the compiled module, outermost first, then the one in the module's own
## directory.  So this file applies to every compile under this checkout,
## the reprobuild test graph (which also passes its own `--nimcache:`), CI and
## a bare `nim c` alike, whatever the working directory.
## `--skipParentCfg` switches it off for modules below the checkout root, so a
## recipe that passes that flag must name its own checkout-local `--nimcache:`.
## Nothing in this repository passes `--skipParentCfg` today.  Its tests run only through
## the typed test list in `repro.nim`, so there is no separate check test;
## `nim dump <file>` shows where a given compile will put its cache.
##
## WINDOWS.  Nim turns the `/` below into `\` on a Windows host.  The layout adds
## `\.nimcache\<module dir>\<module>_d\` in front of Nim's own object file names,
## so keep the checkout root short (about 80 characters) to stay inside MAX_PATH.
block worktreeLocalNimcache:
  var project = projectName()
  if project.len > 4 and project[^4 .. ^1] == ".nim":
    project = project[0 ..< ^4]
  # No project (`nim dump` with no file): nothing to place.  The JS backend
  # has its own convention (a cache next to its output).  `nim e` never
  # generates C, so it never creates the directory.
  if project.len == 0 or getCommand() == "js":
    break worktreeLocalNimcache

  # Plain "/" joins, NOT std/os `/`: NimScript's `/` follows the TARGET OS,
  # so a `--os:windows` cross-compile on a POSIX host would get backslashes.
  let root = thisDir()
  let projDir = projectDir()
  var rel = ""
  if projDir.len >= root.len and projDir[0 ..< root.len] == root:
    rel = projDir[root.len .. ^1]
  else:
    # Cannot happen for a project Nim found this file for (this file is read
    # because it sits in a parent of the project directory).  Stay inside
    # the checkout and stay unique anyway.
    rel = "_outside/"
    for c in projDir:
      rel.add(if c in {'/', '\\', ':'}: '_' else: c)
  while rel.len > 0 and rel[0] in {'/', '\\'}:
    rel = rel[1 .. ^1]

  let suffix =
    if getCommand() == "check": "_check"
    elif defined(release) or defined(danger): "_r"
    else: "_d"
  var cacheDir = root & "/.nimcache"
  if rel.len > 0:
    cacheDir.add("/" & rel)
  switch("nimcache", cacheDir & "/" & project & suffix)
