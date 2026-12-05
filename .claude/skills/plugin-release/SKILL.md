---
name: plugin-release
description: Release a new version of a Supervisor plugin package - version and changelog, build the wheel, test the installed artifact (not the source tree) against the oldest and newest framework in its range, verify what the wheel carries, and identify the exact artifact. Use when the user says "release the plugin", "publish a new version of the package", "cut <package> x.y.z", "/plugin-release".
---

# Releasing a plugin package

A project installs the wheel, not the repository, so the wheel is what gets tested. A release names one exact
artifact (version and hash) that was tested, and nothing else.

## 1. Version and changelog

- The version follows semantic versioning:
  - **patch:** a fix;
  - **minor:** a feature, or a new identifier;
  - **major:** a change a project must act on, such as a renamed identifier, a moved config section or a dropped
    framework version.
- The first release is `1.0.0` once the package's identifiers and config are meant to stay. Until then, use
  `0.x`, where any release may still change them. A package promoted from a project starts at `1.0.0`: the project
  has already saved its identifiers. The scaffold writes `0.1.0`; change it in `pyproject.toml` and the manifest.
- The package's CHANGELOG gains the section, with **Migration** (what `supervisor migrate` or the package's
  migrations change in a project; "none" when nothing does) and **Rollback** (how to go back: the previous version
  plus a snapshot restore, or a tested reverse migration).
- The manifest's `version` equals the package version. Its `framework` range says which framework versions this
  release supports.

## 2. Build, then test what was built

1. **Build** from a clean checkout of the release commit, so build output never lands in the repository: a fresh
   `git clone` or `git worktree add` at that commit. Then build:
   `python -m pip wheel --no-deps --no-build-isolation -w <out> .`. That works offline, with setuptools and wheel
   already installed in the build environment, at the version `pyproject.toml` requires. `--no-build-isolation`
   does not check that version, so compare it yourself first (`python -m pip show setuptools wheel` against
   `[build-system] requires`). When the environment cannot meet it offline, say so in the release record, with the
   version that built the wheel; the tests below on the built wheel are what count.
2. **Check the wheel carries everything** the plugin needs at run time. List its contents
   (`python -m zipfile -l <wheel>`) and compare:
   - the package;
   - `supervisor-plugin.toml`;
   - its config schema's module;
   - its migrations module, if the manifest declares one;
   - any templates or static files it serves.
3. **Keep that file.** Builds are not byte-for-byte reproducible, so the wheel you test is the release; never
   rebuild it afterwards.
4. **In a fresh environment**, with the source checkout out of reach (not on `sys.path`, not the working folder):
   - Install the **oldest** framework release in the range. A framework release is on no package index, so build
     its wheel from its tag the same way (a `git worktree add` at the tag, then `pip wheel --no-deps
     --no-build-isolation`). Install it, then the plugin's wheel (`pip install --no-deps`, into a fresh venv or a
     target folder on `PYTHONPATH`).
   - In a disposable project listing the identity, the plugin must:
     - be found through its entry point;
     - load;
     - pass `supervisor plugin check <identity>` (G5);
     - complete a task on its lane, if it has one.

     The framework repository's `tools/ci_installed_plugin.py <identity> [--lane <adapter>] [--python-job
     <name>] [--config <file>] [--workdir <folder>]` does these steps. It is not in the framework wheel: run the
     copy from the framework tag under test (a `git worktree add` at the tag, as for its wheel); its options need
     framework 2.0.0 or later. `--config` is a YAML file written as `plugins.<identity>`, for a package whose
     config has a required field (without it the section is empty). `--python-job` completes a task on a python
     job the package registers, for a package without a lane. Its temporary project goes under `--workdir` (default:
     the current folder), is removed when it passes and kept, and named, when it fails.
     By hand: a disposable project (`testing.project(tmp_path, plugins=["<identity>"], routing={"plugins":
     {"<identity>": {...}}})`), a task from `testing.make_task` with `job={"adapter": "python", "fn": "<its python
     job>"}` (or a call of its command), then `testing.drive` until `testing.task(layout, "<id>").status` is
     COMPLETE.
   - Run the package's own suite against the installed wheel: copy its `tests/` folder to an empty place and run it
     there, so the source cannot be imported.
5. Repeat step 4 with the **newest** framework release in the range.

## 3. Identify the artifact

Record, for the release:
- the version;
- the wheel's file name and its sha256;
- the source commit;
- the framework versions it was tested against, with the results.

Then tag the source commit with that record in the tag's message. The hash exists only once the wheel is built, so
the tag comes after the build, never before. Before writing it:

- [ ] The commit-message check run over the tag message itself (and, for a package released through a pull
      request, over its own title and body too), not only the commit range.
- [ ] No path to a record that is not in this repository.

- A package in a repository of its own: `git tag -a vX.Y.Z -m "<the record>"`.
- A package under the framework repository's `packages/`: `git tag -a <identity>-vX.Y.Z -m "<the record>"`
  (`text_model-v1.0.0`). A `vX.Y.Z` tag there would be a framework release. Attach the wheel and its sha256 to that
  tag's GitHub release (`gh release create <identity>-vX.Y.Z <wheel> --latest=false --notes "<the record>"`): the
  latest release is the framework's.

## 4. Into a project, and the catalog

- A project takes the release in a maintenance window: its maintenance-window skill (project-upgrade is for the
  framework; a package's first switch is the plugin-promote skill's section 4). Check the wheel's sha256 against
  the release record before installing (`python -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],
  'rb').read()).hexdigest())" <wheel>`), install it, record it with its hash in the project's lock or runbook, then
  migrate, doctor and the suite.
- A package listed in the framework's catalog (`plugins-catalog/index.yaml`, `plugins-catalog/README.md`) gets its
  index entry updated in a pull request to the framework: the version, the artifact hash and the date of the G5
  run. The maintainers re-run G5 on that exact artifact before listing it (the `catalog-review` skill).

## Checks it ends with

- No project's information in the package or the wheel: `supervisor boundary words <package folder> <wheel>`
  (framework 2.0.0 or later) passes, run where the local project-terms file is. It fails, rather than passing,
  without that file.
- G5 on the installed wheel, against the oldest and the newest framework in the range.
- The package's suite on the installed wheel, against both.
- The artifact identified: version, wheel name, sha256, commit and tag. For a package under the framework
  repository's `packages/`, its CI jobs (oldest framework and HEAD) green on the release commit.
- The GitHub release carries a title, not only a tag and a body.
