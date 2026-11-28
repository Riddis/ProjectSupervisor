"""Configuration ownership: a plugin with a manifest owns `plugins.<identity>` in
config/routing.yaml, validated by the pydantic model its manifest names (`config.schema`) before setup() runs, so
invalid configuration is a load failure and leaves nothing registered. `plugin.config()` and `plugin.resources()` keep
the signatures they had before manifests existed:
- `plugin.config(layout, <identity>)` is the whole validated section;
- `plugin.config(layout, <legacy section>)` is the sub-section of that name (a plugin `render` reads `encoder`
  this way).

`plugin.resources()` reads `resources.gpu`; a plugin with a manifest sees only the resources it declares in
`requires.resources`. Plugins without a manifest keep the pre-manifest facade unchanged (tests/test_plugin_config.py).
The pre-1.12.0 reads of the top-level sections `config.legacy_sections` names, and of a top-level `gpu`, are gone
(2.9.0, the supported upgrade floor: `supervisor migrate` has already moved them by the time a project reaches
2.0.0) — `legacy_sections` is still a manifest field, validated the same way at load time
(tests/test_migrations_plugin_config_sections.py), it is just no longer a second place this facade reads from."""
from __future__ import annotations

import sys

import pytest

from supervisor import plugins, testing

EXT = '''
from pydantic import BaseModel
from supervisor import plugin

class Media(BaseModel):
    binary: str = "encoder"
    threads: int = 2

class Settings(BaseModel):
    base_url: str
    timeout_s: int = 30
    media: Media = Media()

READ = {}

def setup(registry):
    READ["whole"] = plugin.config(registry.layout, "notes")
    READ["media"] = plugin.config(registry.layout, "media")
    READ["resources"] = plugin.resources(registry.layout)
    registry.python_job("notes_sync", lambda root, run_dir, **p: {"status": "COMPLETE"})
'''

MANIFEST = '''identity = "notes"
version = "1.0.0"
framework = ">=1.11"
[provides]
python_jobs = ["notes_sync"]
[config]
section = "plugins.notes"
schema = "notes:Settings"
legacy_sections = ["notes", "media"]
{requires}'''


def load(tmp_path, routing: dict, *, requires: str = '[requires]\nresources = ["gpu"]\n', source: str = EXT,
         required: bool = True):
    layout = testing.project(tmp_path, modules={"notes": source}, routing=routing,
                             files={"plugins/notes.toml": MANIFEST.format(requires=requires)},
                             plugins=[{"name": "notes", "required": required}])
    reg = plugins.load(layout)
    module = next((m for n, m in sys.modules.items() if n.endswith(".notes")), None)
    return reg, (module.READ if module is not None else None)


@pytest.fixture(autouse=True)
def _clean():
    testing.reset()
    yield
    testing.reset()


def test_the_plugins_own_section_is_read_validated_and_completed_by_its_schema(tmp_path):
    reg, read = load(tmp_path, {"plugins": {"notes": {"base_url": "http://127.0.0.1:9", "media": {"threads": 4}}},
                                "resources": {"gpu": {"usable_vram_floor_mb": 6500}}})
    assert reg.loaded == ["notes"] and not reg.errors
    assert read["whole"] == {"base_url": "http://127.0.0.1:9", "timeout_s": 30,
                             "media": {"binary": "encoder", "threads": 4}}
    assert read["media"] == {"binary": "encoder", "threads": 4}
    assert read["resources"] == {"gpu": {"usable_vram_floor_mb": 6500}}


def test_old_top_level_sections_are_no_longer_read_a_project_below_the_floor_must_migrate_first(tmp_path):
    """Pre-1.12.0 top-level `notes`/`media`/`gpu` sections used to be read with a DeprecationWarning until
    `supervisor migrate` moved them; below the supported floor (2.0.0, docs/UPDATING.md) that migration has not
    necessarily run, but this facade no longer carries the fallback that papered over it — `plugins.notes` reads
    empty, so the schema's required `base_url` is missing and the plugin fails to load, the same as any other
    project whose config omits a required field, rather than silently and warningly finding it at the old names."""
    reg, _read = load(tmp_path, {"notes": {"base_url": "http://127.0.0.1:9"}, "media": {"binary": "avconv"},
                                 "gpu": {"usable_vram_floor_mb": 6000}})
    assert not reg.loaded
    error = next(e for e in reg.errors if e.startswith("notes:"))
    assert "plugins.notes" in error and "base_url" in error


@pytest.mark.parametrize("required", [True, False], ids=["required", "optional"])
def test_invalid_configuration_is_a_load_failure_and_leaves_nothing_registered(tmp_path, required):
    from supervisor.adapters.python import JOBS
    reg, _read = load(tmp_path, {"plugins": {"notes": {"timeout_s": "soon"}}}, required=required)
    assert not reg.loaded and "notes_sync" not in JOBS
    error = next(e for e in reg.errors if e.startswith("notes:"))
    assert "plugins.notes" in error and "base_url" in error and "timeout_s" in error
    assert bool(reg.blocking) is required


def test_a_section_that_is_not_its_own_is_refused(tmp_path):
    source = EXT.replace('plugin.config(registry.layout, "media")', 'plugin.config(registry.layout, "capacity")')
    reg, _read = load(tmp_path, {"plugins": {"notes": {"base_url": "x"}}}, source=source)
    assert any("capacity" in e and "plugins.notes" in e for e in reg.errors) and not reg.loaded


def test_a_manifest_sees_only_the_resources_it_declares(tmp_path):
    reg, read = load(tmp_path, {"plugins": {"notes": {"base_url": "x"}}, "resources": {"gpu": {"a": 1}}},
                     requires="")
    assert reg.loaded == ["notes"] and read["resources"] == {}


def test_a_legacy_section_owned_by_the_framework_is_refused_before_import(tmp_path):
    marker = tmp_path / "imported.txt"
    trap = f"import pathlib\npathlib.Path({str(marker)!r}).write_text('x')\n" + EXT
    layout = testing.project(tmp_path, modules={"notes": trap}, routing={"limits": {}},
                             files={"plugins/notes.toml": MANIFEST.format(requires="").replace(
                                 'legacy_sections = ["notes", "media"]', 'legacy_sections = ["notes", "limits"]')})
    reg = plugins.load(layout)
    assert not marker.exists() and any("limits" in e and "framework" in e for e in reg.errors)


def test_a_legacy_section_two_manifests_claim_refuses_both(tmp_path):
    other = MANIFEST.format(requires="").replace('"notes"', '"diary"').replace("notes:Settings", "diary:Settings")
    other = other.replace('python_jobs = ["notes_sync"]', 'python_jobs = ["diary_sync"]')
    other = other.replace('"plugins.notes"', '"plugins.diary"')      # both still claim `media`
    layout = testing.project(tmp_path, modules={"notes": EXT, "diary": EXT.replace("notes", "diary")},
                             routing={"plugins": {}},
                             files={"plugins/notes.toml": MANIFEST.format(requires=""),
                                    "plugins/diary.toml": other})
    reg = plugins.load(layout)
    assert not reg.loaded
    assert any(e.startswith("notes:") and "media" in e and "diary" in e for e in reg.errors)


def test_a_schema_in_a_package_module_is_found(tmp_path):
    pkg_init = EXT.replace("from pydantic import BaseModel\n", "from .config import Settings  # noqa: F401\n")
    pkg_init = pkg_init[:pkg_init.index("class Media")] + pkg_init[pkg_init.index("READ = {}"):]
    config_py = EXT[:EXT.index("READ = {}")].replace("from supervisor import plugin\n", "")
    layout = testing.project(tmp_path, routing={"plugins": {"notes": {"base_url": "x"}}},
                             files={"plugins/notes/__init__.py": pkg_init, "plugins/notes/config.py": config_py,
                                    "plugins/notes/supervisor-plugin.toml": MANIFEST.format(requires="").replace(
                                        "notes:Settings", "notes.config:Settings")},
                             plugins=["notes"])
    reg = plugins.load(layout)
    assert reg.loaded == ["notes"], reg.errors
