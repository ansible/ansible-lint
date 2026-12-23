"""Tests for args rule."""

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from ansiblelint.file_utils import Lintable
from ansiblelint.rules import RulesCollection
from ansiblelint.rules.args import ArgsRule, _task_option_key
from ansiblelint.runner import Runner

if TYPE_CHECKING:
    from ansiblelint.utils import Task


def test_args_module_relative_import(default_rules_collection: RulesCollection) -> None:
    """Validate args check of a module with a relative import."""
    lintable = Lintable(
        "examples/playbooks/module_relative_import.yml",
        kind="playbook",
    )
    result = Runner(lintable, rules=default_rules_collection).run()
    assert len(result) == 1, result
    assert result[0].lineno in [5, 7]
    assert result[0].filename == "examples/playbooks/module_relative_import.yml"
    assert result[0].tag == "args[module]"
    assert result[0].message == "missing required arguments: name"


def test_args_module_import_keeps_module_registered(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Ensure args validation preserves import semantics for module execution."""
    module_path = tmp_path / "module_with_import_time_assert.py"
    module_name = "tmp.module_with_import_time_assert"
    module_path.write_text(
        "import sys\n"
        "if sys.modules.get(__name__) is None:\n"
        "    raise RuntimeError('module not registered during import')\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "ansiblelint.rules.args.load_plugin",
        lambda module_name: SimpleNamespace(
            plugin_resolved_path=str(module_path),
            plugin_resolved_name=module_name,
            resolved_fqcn="tmp.module_with_import_time_assert",
        ),
    )
    monkeypatch.delitem(sys.modules, module_name, raising=False)

    class MockTask:
        action: dict[str, Any] = {"__ansible_module_original__": module_name}
        raw_task: dict[str, Any] = {"args": {}}
        line = 1

        def __getitem__(self, key: str) -> object:
            return getattr(self, key)

    results = ArgsRule().matchtask(
        cast("Task", MockTask()),
        file=Lintable("test.yml", kind="tasks"),
    )

    assert results == []
    assert module_name not in sys.modules


def test_args_module_import_restores_existing_module(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Ensure args validation restores an existing module after import."""
    module_path = tmp_path / "module_with_existing_import.py"
    module_name = "tmp.module_with_existing_import"
    module_path.write_text("VALUE = 'loaded'\n", encoding="utf-8")
    existing_module = ModuleType(module_name)

    monkeypatch.setattr(
        "ansiblelint.rules.args.load_plugin",
        lambda module_name: SimpleNamespace(
            plugin_resolved_path=str(module_path),
            plugin_resolved_name=module_name,
            resolved_fqcn="tmp.module_with_existing_import",
        ),
    )
    monkeypatch.setitem(sys.modules, module_name, existing_module)

    class MockTask:
        action: dict[str, Any] = {"__ansible_module_original__": module_name}
        raw_task: dict[str, Any] = {"args": {}}
        line = 1

        def __getitem__(self, key: str) -> object:
            return getattr(self, key)

    results = ArgsRule().matchtask(
        cast("Task", MockTask()),
        file=Lintable("test.yml", kind="tasks"),
    )

    assert results == []
    assert sys.modules[module_name] is existing_module


def test_args_rule_skips_when_resolved_path_is_lint_mock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """ArgsRule returns no matches for ansible-lint mock stubs."""
    from ansiblelint.constants import MOCK_MODULE_MARKER

    stub_path = tmp_path / "stub_module.py"
    stub_path.write_text(
        f"{MOCK_MODULE_MARKER}\n"
        "from ansible.module_utils.basic import AnsibleModule\n"
        "def main():\n"
        "    AnsibleModule(argument_spec=dict()).exit_json()\n",
        encoding="utf-8",
    )
    module_name = "fake_ns.fake_coll.fake_module"

    monkeypatch.setattr(
        "ansiblelint.rules.args.load_plugin",
        lambda _name: SimpleNamespace(
            plugin_resolved_path=str(stub_path),
            plugin_resolved_name=module_name,
            resolved_fqcn=module_name,
        ),
    )

    class MockTask:
        action: dict[str, Any] = {
            "__ansible_module_original__": module_name,
            "unsupported_arg": True,
        }
        raw_task: dict[str, Any] = {"args": {}}
        line = 1

        def __getitem__(self, key: str) -> object:
            return getattr(self, key)

    results = ArgsRule().matchtask(
        cast("Task", MockTask()),
        file=Lintable("test.yml", kind="tasks"),
    )
    assert results == []


@pytest.mark.parametrize(
    ("options", "expected"),
    (
        pytest.param({"update_cache": True}, "update_cache", id="name"),
        pytest.param({"update-cache": True}, "update-cache", id="alias"),
        pytest.param(
            {"update_cache": True, "update-cache": False},
            "update-cache",
            id="name_and_alias",
        ),
        pytest.param({}, "update_cache", id="missing"),
    ),
)
def test_task_option_key(options: dict[str, Any], expected: str) -> None:
    """Find the task key whose value ansible-core validates."""
    argument_spec = {"update_cache": {"type": "bool", "aliases": ["update-cache"]}}
    assert _task_option_key(options, "update_cache", argument_spec) == expected


def test_args_parse_failed_msg_aliased_list_choice() -> None:
    """Report a list value set by an alias instead of crashing."""

    class MockTask:
        action: dict[str, Any] = {"checksum": ["bogus"]}
        line = 1

        def __getitem__(self, key: str) -> object:
            return getattr(self, key)

    failed_msg = '{"msg": "value of checksum_algorithm must be one of: md5, sha1"}'
    argument_spec = {"checksum_algorithm": {"aliases": ["checksum"]}}
    results = ArgsRule()._parse_failed_msg(  # ruff:ignore[private-member-access]
        failed_msg, cast("Task", MockTask()), "stat", argument_spec=argument_spec
    )
    assert len(results) == 1
