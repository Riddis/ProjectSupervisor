"""Gate G1 (supervisor.boundary): every rule with prohibited and legitimate examples, the explicit exception lists,
and the framework itself passing. Each case builds a throwaway framework root (a supervisor/ folder + boundary.toml)
so the rules are tested apart from the repository's own baseline."""
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from supervisor import boundary

REPO = Path(__file__).resolve().parents[1]

BASE_CONFIG = """
[imports]
allowed = ["yaml", "pydantic"]
dynamic_loaders = ["supervisor/plugins.py"]
[literals]
allowed_url_hosts = ["github.com"]
user_names = ["jdoe"]
[vendor]
terms = ["claude", "codex", "gpt", "openai"]
files = ["supervisor/adapters/claude_cli.py"]
"""


def framework(tmp_path, files: dict[str, str], config: str = BASE_CONFIG) -> Path:
    root = tmp_path / "fw"
    (root / "supervisor").mkdir(parents=True)
    (root / "boundary.toml").write_text(config, encoding="utf-8")
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def rules(root, **kw):
    report = boundary.check(root, user_names=kw.pop("user_names", None) or ["jdoe"])
    return [(f.rule, f.path, f.text) for f in report.violations], report


# ---------------------------------------------------------------- G1a

@pytest.mark.parametrize("code,module", [
    ("import plugins.render\n", "plugins.render"),                  # a project's plugin
    ("from engine.qa import score\n", "engine.qa"),                       # a project's own package
    ("import supervisor_plugin_textgen\n", "supervisor_plugin_textgen"),        # a plugin package
    ("import importlib\nimportlib.import_module('plugins.bench')\n", "plugins.bench"),
])
def test_g1a_refuses_imports_of_project_or_plugin_code(tmp_path, code, module):
    found, _ = rules(framework(tmp_path, {"supervisor/mod.py": code}))
    assert ("G1a", "supervisor/mod.py", module) in found


@pytest.mark.parametrize("code", [
    "from importlib import import_module as load\nload('plugins.bench')\n",
    "from importlib import import_module as load\nname = 'x'\nload(name)\n",
    "import importlib\nload = importlib.import_module\nagain = load\nagain('plugins.bench')\n",
    "import importlib\ngetattr(importlib, 'import_module')('plugins.bench')\n",
    "import functools, importlib\nf = functools.partial(importlib.import_module, 'plugins.bench')\n",
    "import importlib\nmods = list(map(importlib.import_module, ['plugins.bench']))\n",
    "from importlib.util import spec_from_file_location as locate\nlocate('m', 'p.py')\n",
    "import runpy\nrunpy.run_path('plugin.py')\n",
    "from builtins import __import__ as imp\nimp('plugins.bench')\n",
])
def test_g1a_sees_dynamic_imports_however_the_loader_is_named(tmp_path, code):
    """Review of 1.9.0 (P2): an alias of import_module (`as load`, an assignment, getattr, partial) escaped G1a."""
    found, _ = rules(framework(tmp_path, {"supervisor/mod.py": code}))
    assert any(r == "G1a" and p == "supervisor/mod.py" for r, p, _ in found), found


@pytest.mark.timeout(20)
@pytest.mark.parametrize("code,expected", [
    # rebinding to two different loaders made the old fixpoint flip between them forever
    ("import importlib, runpy\nload = importlib.import_module\nload = runpy.run_path\nload('plugin.py')\n",
     "dynamic import_module/run_path() outside the listed loaders"),
    ("import importlib, runpy\nload = runpy.run_path\nload = importlib.import_module\nload('plugins.bench')\n",
     "dynamic import_module/run_path() outside the listed loaders"),
    ("import importlib\na = importlib.import_module\nb = a\na = b\nb('plugins.bench')\n", "dynamic import"),
])
def test_g1a_alias_analysis_ends_on_rebinding_and_cycles(tmp_path, code, expected):
    """Review of 1.9.0, second round (P2): a name rebound to different loaders never let the alias fixpoint settle.
    A name that may be any of several loaders is judged as all of them: a path loader among them means a literal
    argument proves nothing, so the call is allowed only in a listed loader file."""
    report = boundary.check(framework(tmp_path, {"supervisor/mod.py": code}), user_names=[])
    details = [f.detail for f in report.violations if f.rule == "G1a"]
    assert any(expected in d for d in details), details


def test_g1a_an_aliased_loader_with_a_framework_or_stdlib_name_passes(tmp_path):
    code = ("from importlib import import_module as load\nload('json')\nload('supervisor.adapters')\n"
            "socket = __import__('socket')\n")
    found, _ = rules(framework(tmp_path, {"supervisor/mod.py": code}))
    assert found == []


def test_g1a_refuses_a_computed_dynamic_import_outside_the_loader(tmp_path):
    code = "import importlib\nname = 'x'\nimportlib.import_module(name)\n"
    found, _ = rules(framework(tmp_path, {"supervisor/mod.py": code, "supervisor/plugins.py": code}))
    assert [f for f in found if f[0] == "G1a"] == [("G1a", "supervisor/mod.py", "")]   # the loader may


def test_g1a_allows_stdlib_the_framework_and_declared_dependencies(tmp_path):
    code = ("from __future__ import annotations\nimport os, json\nimport yaml\nfrom pydantic import BaseModel\n"
            "from supervisor import tasks\nfrom .store import now_iso\nimport importlib\n"
            "importlib.import_module('supervisor.adapters')\n")
    tmpl = "from plugins import mine\n"                                # the template is project code
    found, _ = rules(framework(tmp_path, {"supervisor/mod.py": code, "supervisor/template/plugins/x.py": tmpl}))
    assert found == []


def test_g1a_allowed_list_covers_every_declared_dependency():
    """boundary.toml's import list is the import-name form of pyproject's dependencies and ui extra, no more."""
    py = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    import re
    dists = {re.split(r"[<>=!~\[ ]", d)[0].lower() for d in py["dependencies"] + py["optional-dependencies"]["ui"]}
    import_name = {"pydantic": "pydantic", "typer": "typer", "ruamel.yaml": "ruamel", "pyyaml": "yaml",
                   "psutil": "psutil", "pillow": "PIL",
                   "requests": "requests", "packaging": "packaging",
                   "fastapi": "fastapi", "uvicorn": "uvicorn",
                   "jinja2": "jinja2", "python-multipart": "multipart"}
    assert dists == set(import_name), "a dependency changed: update this map and boundary.toml [imports] allowed"
    allowed = set(boundary.load_config(REPO)["imports"]["allowed"])
    assert set(import_name.values()) <= allowed and allowed - set(import_name.values()) == {"starlette"}  # fastapi's


# ---------------------------------------------------------------- G1b

@pytest.mark.parametrize("line,text", [
    ('ROOT = "D:\\\\Repos\\\\Project"\n', "D:\\\\Repos\\\\Project"),
    ("path = 'C:/work/thing'\n", "C:/work/thing"),
    ("# see /home/alice/projects\n", "/home/alice"),
    ("cache = r'C:\\Users\\bob\\AppData'\n", "C:\\Users\\bob\\AppData"),
    ('URL = "https://render.mycompany.io/api"\n', "render.mycompany.io"),
    ('RENDER = "http://render-box.local:8188/"\n', "render-box.local"),        # mDNS: a real machine (review P2)
    ('HOST = "10.0.4.17"\n', "10.0.4.17"),
    ("# ask jane.doe@acme-corp.com\n", "jane.doe@acme-corp.com"),
    ("# written by jdoe\n", "jdoe"),
])
def test_g1b_refuses_project_specific_literals(tmp_path, line, text):
    found, _ = rules(framework(tmp_path, {"supervisor/mod.py": line}))
    assert any(r == "G1b" and t == text for r, _, t in found), found


@pytest.mark.parametrize("line", [
    'HOST = "127.0.0.1"\n', 'BIND = "0.0.0.0"\n', 'url = f"http://{host}:{port}/"\n', 'u = "http://localhost:8790/"\n',
    'u = "http://[::1]:80/"\n', 'u = "https://example.com/x"\n', 'u = "https://shop.example.test/a"\n',
    'u = "https://github.com/owner/repo"\n', "# remote: git@github.com:you/project.git\n",
    "# mail noreply@example.org\n", 'p = "state/tasks/T-01.yaml"\n', 'v = "1.8.4"\n',
    "drive = d[1] == ':'\n", 'ratio = "16:9"\n',
])
def test_g1b_allows_loopback_reserved_names_and_relative_paths(tmp_path, line):
    found, _ = rules(framework(tmp_path, {"supervisor/mod.py": line}))
    assert [f for f in found if f[0] == "G1b"] == []


def test_g1b_exceptions_are_explicit_per_file(tmp_path):
    cfg = BASE_CONFIG + '\n[[literals.allowed]]\nfile = "supervisor/a.py"\ntext = \'D:\\demo\'\n'
    root = framework(tmp_path, {"supervisor/a.py": "x = r'D:\\demo'\n", "supervisor/b.py": "x = r'D:\\demo'\n"},
                     config=cfg)
    found, _ = rules(root)
    assert [(r, p) for r, p, _ in found if r == "G1b"] == [("G1b", "supervisor/b.py")]


def test_g1b_a_file_that_cannot_be_decoded_is_a_violation_not_a_skip(tmp_path):
    """A file in an encoding other than UTF-8 used to be silently skipped by every rule that reads file
    contents, so a script saved as UTF-16 (PowerShell's own default) and carrying a real host and a drive
    path, both of which G1b refuses in an ordinary text file, passed the check unseen."""
    root = framework(tmp_path, {"supervisor/mod.py": "x = 1\n"})
    payload = "RENDER = 'https://render.mycompany.io/api'\nSHARE = 'D:\\\\Repos\\\\Project'\n"
    (root / "supervisor" / "other.ps1").write_bytes(payload.encode("utf-16"))
    _, report = rules(root)
    assert any(f.rule == "G1b" and "decoded" in f.detail for f in report.violations), report.violations


def test_g1b_an_undecodable_file_is_allowed_the_same_explicit_way_as_any_other_hit(tmp_path):
    """Every other G1b hit can be excused by a `[[literals.allowed]]` entry naming the file and the text; the
    decode finding was appended with no such check, so the first package file that legitimately cannot be UTF-8
    (the suffix list includes extensionless names) could only be excused by editing the rule. The finding
    reports the text an entry has to name, so the exception is written the same way as all the others."""
    cfg = BASE_CONFIG + '\n[[literals.allowed]]\nfile = "supervisor/listed.bin.txt"\ntext = "<undecodable>"\n'
    root = framework(tmp_path, {"supervisor/mod.py": "x = 1\n"}, config=cfg)
    payload = "SHARE = 'D:\\\\Repos\\\\Project'\n".encode("utf-16")
    (root / "supervisor" / "listed.bin.txt").write_bytes(payload)
    (root / "supervisor" / "unlisted.bin.txt").write_bytes(payload)
    _, report = rules(root)
    decode = [f for f in report.violations if "decoded" in f.detail]
    assert [f.path for f in decode] == ["supervisor/unlisted.bin.txt"], report.violations
    assert decode[0].text == "<undecodable>"


def test_g1b_an_undecodable_py_file_is_flagged_not_a_crash(tmp_path):
    """G1a's own `ast.parse(p.read_text(...))` used to let `UnicodeDecodeError` propagate out of `check()`
    uncaught (it only catches `SyntaxError`), aborting the whole gate before G1b's own undecodable-file finding
    ever ran - on a `.py` file, the most common kind under the package."""
    root = framework(tmp_path, {"supervisor/mod.py": "x = 1\n"})
    payload = "RENDER = 'https://render.mycompany.io/api'\n"
    (root / "supervisor" / "other.py").write_bytes(payload.encode("utf-16"))
    _, report = rules(root)                                   # must not raise
    assert any(f.rule == "G1b" and f.path == "supervisor/other.py" and "decoded" in f.detail
              for f in report.violations), report.violations


# ---------------------------------------------------------------- G1c

def test_g1c_refuses_vendor_names_outside_the_listed_files(tmp_path):
    root = framework(tmp_path, {"supervisor/adapters/claude_cli.py": "LANE = 'claude'\n",
                                "supervisor/gate.py": "if adapter == 'codex_cli':\n    pass\n",
                                "supervisor/ui/x.html": "<p>Powered by GPT-5</p>\n"})
    found, _ = rules(root)
    assert sorted((p, t) for r, p, t in found if r == "G1c") == [("supervisor/gate.py", "codex"),
                                                                ("supervisor/ui/x.html", "GPT")]


def test_g1c_does_not_match_inside_other_words_and_reports_stale_entries(tmp_path):
    root = framework(tmp_path, {"supervisor/mod.py": "precodexed = 'gptx'  # sclaudes\n",
                                "supervisor/adapters/claude_cli.py": "nothing here\n"})
    found, report = rules(root)
    assert [f for f in found if f[0] == "G1c"] == []
    assert any("supervisor/adapters/claude_cli.py" in n and "remove it" in n for n in report.notes)


# The framework's own `boundary.toml` vendor list, injected here as a parameter rather than read off this
# machine's own installed tools: the current model-family names it must carry, one case per name so a single
# still-missing name fails on its own instead of being hidden inside one combined assertion.
CURRENT_MODEL_NAMES = ["grok", "gemma", "phi", "kimi", "glm", "fable"]


@pytest.mark.parametrize("name", CURRENT_MODEL_NAMES)
def test_g1c_vendor_terms_carry_current_model_names(name):
    terms = {t.lower() for t in boundary.load_config(REPO)["vendor"]["terms"]}
    assert name in terms, f"{name!r} is a current model name the vendor term list does not carry"


# ---------------------------------------------------------------- evidence, CLI, the framework itself

def test_module_entry_point_exit_codes(tmp_path):
    clean = framework(tmp_path, {"supervisor/mod.py": "x = 1\n"})
    run = lambda root: subprocess.run([sys.executable, "-m", "supervisor.boundary", "--root", str(root), "--json"],
                                      cwd=REPO, capture_output=True, text=True, env={"CI": "1", "PATH": ""}, check=False)
    ok = run(clean)
    assert ok.returncode == 0 and json.loads(ok.stdout)["ok"] is True
    (clean / "supervisor" / "bad.py").write_text("import plugins\n", encoding="utf-8")
    bad = run(clean)
    assert bad.returncode == 1 and json.loads(bad.stdout)["violations"][0]["rule"] == "G1a"
    (clean / "boundary.toml").unlink()
    assert run(clean).returncode == 2


def test_a_root_without_the_package_cannot_pass(tmp_path):
    """Review of 1.9.0 (P2): `--root` at a folder with boundary.toml but no supervisor/ scanned nothing and said OK."""
    empty = tmp_path / "elsewhere"
    empty.mkdir()
    (empty / "boundary.toml").write_text(BASE_CONFIG, encoding="utf-8")
    with pytest.raises(boundary.ConfigError, match="nothing to check"):
        boundary.check(empty, user_names=[])
    (empty / "supervisor").mkdir()
    (empty / "supervisor" / "README.md").write_text("no code here\n", encoding="utf-8")
    assert boundary.run(empty, echo=lambda *_: None) == 2


def test_the_framework_package_passes_its_own_boundary_check():
    """G1a-c against this repository's own baseline. G1d (project information) runs here with an injected, empty
    word list -- its own machine-dependent self-check, with the real local file, is
    test_boundary_project_info.py::test_the_framework_repository_holds_no_project_information, which skips cleanly
    when a machine has no such file (this rule, F21: this test must not)."""
    report = boundary.check(REPO, user_names=[], terms={}, allowed={})
    assert report.ok, "\n".join(str(f) for f in report.violations)
    assert report.notes == [], report.notes


def test_the_self_check_never_reads_the_machines_real_project_terms_file(monkeypatch):
    """this rule, F21: the self-check above must pass on a machine with no local project-terms file, and must not depend
    on whatever words a contributor's own file happens to list. Prove it by making the real loaders explode: the
    self-check must still pass, because it hands G1d its own injected (empty) word list instead of falling through
    to `boundary.check`'s load-from-home-directory sentinel."""
    def boom(*_a, **_kw):
        raise AssertionError("the self-check must not read the machine's real project-terms file")
    monkeypatch.setattr(boundary, "load_project_terms", boom)
    monkeypatch.setattr(boundary, "load_package_allowances", boom)
    test_the_framework_package_passes_its_own_boundary_check()
