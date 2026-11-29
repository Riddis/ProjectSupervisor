"""CI for the plugin packages kept in this repository (packages/<distribution>/, docs/PLUGIN_STANDARD.md,
"Packages in the framework repository"), from 2.0.0.

    python tools/ci_package.py matrix [--github-output <file>]
    python tools/ci_package.py run packages/<distribution> --framework <vX.Y.Z | HEAD> [--workdir <folder>]

`matrix` lists every folder under packages/ that holds a pyproject.toml, against the oldest framework release and
the newest *released* framework release (both `vX.Y.Z` tags, never a package's `<identity>-vX.Y.Z`) in its
manifest's `framework` range, and against HEAD - deduplicated by (package, framework), so a package whose
oldest-in-range is already its newest-in-range gets two legs, not three. It prints the GitHub Actions matrix as
JSON, or writes `matrix=` and `count=` to `--github-output`.

`run` tests one package as a project installs it, with no source on the path:
1. the framework's wheel is built from that ref (`git archive`, never the working tree), with SOURCE_DATE_EPOCH set
   to that ref's own commit time; the package's wheel is built *twice*, from a copy of its folder, with
   SOURCE_DATE_EPOCH set to the package's own last commit time - and `run` refuses if the two sha256 differ (a
   rebuild of one source, one toolchain, one run reproduces its own digest; it does not promise that a rebuild
   on another machine or another day reproduces a *published* digest - a toolchain, interpreter or platform change
   still moves one);
2. a fresh virtual environment there gets the framework wheel with its `dev` and `ui` extras, then the package's;
3. tools/ci_installed_plugin.py proves it installed (found, loaded, G5, a task on its lane or python job), with
   the options the package's pyproject.toml gives under `[tool.supervisor.ci]`: `lane`, `python_job`, and a
   `config` table written as its `plugins.<identity>` section;
4. the package's `tests/` folder, copied to an empty folder, runs there against the installed wheel, its temporary
   files in the work folder (never the system's temporary folder, which a sandboxed runner may refuse).

Exits non-zero, naming the step, on any failure. The project words scan (`supervisor boundary words`) needs the
owner's local word list, so it is a release check (plugin-release), not a CI step."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = "packages"
RELEASE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
PACKAGE_DIR = re.compile(r"^supervisor-plugin-")
SKIP = shutil.ignore_patterns("build", "dist", "*.egg-info", "__pycache__", ".pytest_cache", "runs")


def packages(root: Path | None = None) -> list[Path]:
    """Every `packages/supervisor-plugin-<name>/` folder - a plugin package directory by its own naming
    convention (docs/PLUGIN_STANDARD.md, "Where a package lives"). One with no `pyproject.toml` fails here rather
    than being dropped from the list with no trace: a package the listing silently skips never gets a CI job for
    it, which is a worse failure mode than a loud one at the one place that would have caught it."""
    folder = (root or ROOT) / PACKAGES
    if not folder.is_dir():
        return []
    found = []
    for d in sorted(folder.iterdir()):
        if not d.is_dir() or not PACKAGE_DIR.match(d.name):
            continue
        if not (d / "pyproject.toml").is_file():
            raise SystemExit(f"{d}: a plugin package directory with no pyproject.toml")
        found.append(d)
    return found


def manifest(package: Path) -> dict:
    """The package's supervisor-plugin.toml (inside its Python package, not under tests/ or build/)."""
    found = [p for p in package.rglob("supervisor-plugin.toml")
             if not {"tests", "build", "dist"} & set(p.relative_to(package).parts)]
    if len(found) != 1:
        raise SystemExit(f"{package}: expected one supervisor-plugin.toml, found {len(found)}")
    return tomllib.loads(found[0].read_text(encoding="utf-8"))


def ci_options(package: Path) -> dict:
    doc = tomllib.loads((package / "pyproject.toml").read_text(encoding="utf-8"))
    return ((doc.get("tool") or {}).get("supervisor") or {}).get("ci") or {}


def releases(root: Path | None = None) -> list[str]:
    """The framework's release tags, oldest first."""
    out = subprocess.run(["git", "-C", str(root or ROOT), "tag", "--list"], capture_output=True, text=True, check=True).stdout
    tags = [t for t in out.split() if RELEASE_TAG.match(t)]
    return sorted(tags, key=lambda t: tuple(int(n) for n in RELEASE_TAG.match(t).groups()))


def oldest_in_range(spec: str, tags: list[str]) -> str | None:
    from packaging.specifiers import SpecifierSet
    rng = SpecifierSet(spec)
    return next((t for t in tags if rng.contains(t[1:], prereleases=False)), None)


def newest_in_range(spec: str, tags: list[str]) -> str | None:
    """The newest *released* tag in range (`tags` is oldest first) - never HEAD, never a package's own tag."""
    from packaging.specifiers import SpecifierSet
    rng = SpecifierSet(spec)
    return next((t for t in reversed(tags) if rng.contains(t[1:], prereleases=False)), None)


def matrix(root: Path | None = None) -> dict:
    """Oldest release in range, newest release in range, and HEAD - deduplicated by (package, framework), because a
    package whose oldest-in-range is already its newest-in-range would otherwise produce two legs with one name."""
    include, tags = [], releases(root)
    for package in packages(root):
        spec = manifest(package)["framework"]
        oldest, newest = oldest_in_range(spec, tags), newest_in_range(spec, tags)
        if not oldest:
            print(f"note: {package.name}: no framework release in {spec} yet; HEAD only", file=sys.stderr)
        legs, seen = [], set()
        for framework in (oldest, newest, "HEAD"):
            if framework is None or (package.name, framework) in seen:
                continue
            seen.add((package.name, framework))
            legs.append({"package": package.name, "framework": framework})
        include.extend(legs)
    return {"include": include}


def commit_epoch(repo: Path, ref: str, path: str | None = None) -> str:
    """The last commit time touching `ref` (and, if given, scoped to one `path` inside it), as a string for
    SOURCE_DATE_EPOCH - so a wheel built from the same source twice embeds the same file timestamps."""
    args = ["git", "-C", str(repo), "log", "-1", "--format=%ct", ref]
    if path is not None:
        args += ["--", path]
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout.strip()
    if not out:
        raise SystemExit(f"{repo}: no commit found for SOURCE_DATE_EPOCH (ref={ref!r}, path={path!r})")
    return out


def reproducible_wheel(src: Path, out: Path, epoch: str) -> tuple[str, str]:
    """Build src's wheel twice into separate folders under `out`, both with SOURCE_DATE_EPOCH=`epoch`, and refuse
    when the two sha256 differ. Proves "two builds of one source, one toolchain, one run produce one digest" - not
    that a rebuild on another machine or another day reproduces a *published* digest (a toolchain, interpreter or
    platform change still moves one)."""
    env = {**os.environ, "SOURCE_DATE_EPOCH": epoch}
    name, digests = None, []
    for leg in ("a", "b"):
        folder = out / leg
        folder.mkdir(parents=True)
        proc = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(folder), str(src)],
                              capture_output=True, text=True, env=env, check=False)
        if proc.returncode != 0:
            raise SystemExit(f"FAIL building {src.name}'s wheel ({leg}): {proc.stdout}{proc.stderr}")
        wheel = next(folder.glob("*.whl"))
        name = name or wheel.name
        digests.append(hashlib.sha256(wheel.read_bytes()).hexdigest())
    if digests[0] != digests[1]:
        raise SystemExit(f"FAIL: {src.name}'s wheel is not reproducible: {digests[0]} != {digests[1]}")
    return name, digests[0]


def _step(n: int, what: str, cmd: list[str], **kw) -> None:
    print(f"{n} {what}: {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, check=False, **kw)
    if proc.returncode != 0:
        raise SystemExit(f"FAIL at step {n} ({what}): exit {proc.returncode}")


def run(package: Path, framework: str, workdir: Path) -> int:
    package = package.resolve()
    if not (package / "pyproject.toml").is_file():
        raise SystemExit(f"{package}: not a package folder (no pyproject.toml)")
    identity = manifest(package)["identity"]
    work = workdir.resolve() / f"{package.name}-{framework}"
    if work.exists():
        shutil.rmtree(work)
    wheels = work / "wheels"
    wheels.mkdir(parents=True)

    fw_src = work / "framework-src"
    fw_src.mkdir()
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", framework], capture_output=True,
                             check=False)
    if archive.returncode != 0:
        raise SystemExit(f"FAIL at step 1: git archive {framework}: {archive.stderr.decode(errors='replace')}")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as t:
        t.extractall(fw_src, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))   # 3.11.4+
    fw_epoch = commit_epoch(ROOT, framework)
    _step(1, f"the framework's wheel at {framework}",
          [sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(wheels), str(fw_src)],
          env={**os.environ, "SOURCE_DATE_EPOCH": fw_epoch})
    pkg_src = work / "package-src"
    shutil.copytree(package, pkg_src, ignore=SKIP)
    pkg_epoch = commit_epoch(ROOT, "HEAD", str(package.relative_to(ROOT)))
    print(f"1 the package's wheel, built twice to compare: pip wheel --no-deps -q -w <two folders> {pkg_src}"
          f" (SOURCE_DATE_EPOCH={pkg_epoch})", flush=True)
    pkg_wheel_name, pkg_digest = reproducible_wheel(pkg_src, work / "repro", pkg_epoch)
    shutil.copy2(work / "repro" / "a" / pkg_wheel_name, wheels / pkg_wheel_name)
    shutil.rmtree(work / "repro")
    print(f"  reproducible: {pkg_wheel_name} sha256={pkg_digest}")
    shutil.rmtree(fw_src)
    shutil.rmtree(pkg_src)
    fw_wheel = next(wheels.glob("supervisor_framework-*.whl"))
    pkg_wheel = next(w for w in wheels.glob("*.whl") if w != fw_wheel)
    print(f"  wheels: {fw_wheel.name}, {pkg_wheel.name}")

    env_dir = work / "env"
    _step(2, "a fresh environment", [sys.executable, "-m", "venv", str(env_dir)])
    py = env_dir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    _step(2, "the framework, installed", [str(py), "-m", "pip", "install", "-q", f"{fw_wheel}[dev,ui]"])
    _step(2, "the package, installed", [str(py), "-m", "pip", "install", "-q", str(pkg_wheel)])

    opts = ci_options(package)
    out = work / "run"
    out.mkdir()
    tool = out / "ci_installed_plugin.py"
    shutil.copy2(ROOT / "tools" / "ci_installed_plugin.py", tool)
    cmd = [str(py), str(tool), identity, "--workdir", str(out)]
    if opts.get("lane"):
        cmd += ["--lane", str(opts["lane"])]
    if opts.get("python_job"):
        cmd += ["--python-job", str(opts["python_job"])]
    if opts.get("config"):
        cfg = out / "config.json"                       # JSON is YAML: the tool reads it with yaml.safe_load
        cfg.write_text(json.dumps(opts["config"]), encoding="utf-8")
        cmd += ["--config", str(cfg)]
    _step(3, "installed: found, loaded, G5, a task", cmd, cwd=str(out), env=_env())

    tests = work / "suite" / "tests"
    shutil.copytree(package / "tests", tests, ignore=SKIP)
    _step(4, "the package's suite on the installed wheel",
          [str(py), "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={work / 'suite' / 'tmp'}", "tests"],
          cwd=str(tests.parent), env=_env())
    print(f"OK: {package.name} on framework {framework}")
    return 0


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "SUPERVISOR_ROOT")}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python tools/ci_package.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    m = sub.add_parser("matrix")
    m.add_argument("--github-output", default=None)
    r = sub.add_parser("run")
    r.add_argument("package")
    r.add_argument("--framework", required=True, help="a framework release tag (vX.Y.Z) or HEAD")
    r.add_argument("--workdir", default="package-ci")
    args = ap.parse_args(argv)
    if args.command == "matrix":
        doc = matrix()
        if args.github_output:
            with open(args.github_output, "a", encoding="utf-8") as f:
                f.write(f"matrix={json.dumps(doc)}\ncount={len(doc['include'])}\n")
        print(json.dumps(doc, indent=2))
        return 0
    return run(Path(args.package), args.framework, Path(args.workdir))


if __name__ == "__main__":
    sys.exit(main())
