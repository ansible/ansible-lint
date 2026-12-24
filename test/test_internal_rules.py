"""Tests for internal rules."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from ansiblelint._internal.rules import BaseRule
from ansiblelint.constants import RC
from ansiblelint.file_utils import Lintable
from ansiblelint.rules import AnsibleLintRule, RulesCollection
from ansiblelint.runner import Runner
from ansiblelint.testing import run_ansible_lint

if TYPE_CHECKING:
    from pathlib import Path

    from ansiblelint.app import App


def test_base_rule_url() -> None:
    """Test that rule URL is set to expected value."""
    rule = BaseRule()
    assert rule.url == "https://docs.ansible.com/projects/lint/rules/"


@pytest.mark.parametrize(
    ("path"),
    (
        pytest.param(
            "examples/playbooks/incorrect_module_args.yml",
            id="playbook",
        ),
    ),
)
def test_incorrect_module_args(
    path: str,
    default_rules_collection: RulesCollection,
) -> None:
    """Check that we fail when file encoding is wrong."""
    runner = Runner(path, rules=default_rules_collection)
    matches = runner.run()
    assert len(matches) == 1, matches
    assert matches[0].rule.id == "load-failure"
    assert "Failed to find required 'name' key in include_role" in matches[0].message
    assert matches[0].tag == "internal-error"


def test_rule_exception_produces_internal_error(app: App) -> None:
    """A rule that raises must produce an internal-error match.

    The exception is reported instead of being silently dropped, while other
    rules still run on the same file.
    """

    class RaisingRule(AnsibleLintRule):
        """Rule that raises inside its match method."""

        id = "raising-rule"
        tags = ["idiom"]

        def match(self, line: str) -> bool:
            """Raise an unexpected exception."""
            msg = "boom"
            raise RuntimeError(msg)

    class OtherRule(AnsibleLintRule):
        """Rule matching every line, must still run after a rule crashed."""

        id = "other-rule"
        tags = ["idiom"]

        def match(self, line: str) -> bool:
            """Match every inspected line."""
            return True

    collection = RulesCollection(app=app)
    collection.register(RaisingRule())
    collection.register(OtherRule())

    matches = collection.run(Lintable("playbook.yml", content="---\n- foo: bar\n"))

    # The raising rule produced a single internal-error match
    internal_errors = [match for match in matches if match.rule.id == "internal-error"]
    assert len(internal_errors) == 1
    assert internal_errors[0].tag == "internal-error"
    assert "RaisingRule.matchlines" in internal_errors[0].message
    assert "boom" in internal_errors[0].message
    # while other rules kept running on the same file
    assert any(match.rule.id == "other-rule" for match in matches)


def test_raising_custom_rule_fails_run(tmp_path: Path) -> None:
    """A raising custom rule makes the run report a failure, not a clean pass."""
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "raising_rule.py").write_text(
        '"""Custom rule that always raises."""\n'
        "from ansiblelint.rules import AnsibleLintRule\n"
        "\n"
        "class RaisingRule(AnsibleLintRule):\n"
        '    """Rule that raises inside matchtask."""\n'
        '    id = "raising-rule"\n'
        '    tags = ["idiom"]\n'
        "    def matchtask(self, task, file=None):\n"
        '        raise RuntimeError("boom")\n',
        encoding="utf-8",
    )
    playbook = tmp_path / "playbook.yml"
    playbook.write_text(
        "---\n- name: Demo\n  hosts: localhost\n  tasks:\n"
        "    - name: Ping\n      ansible.builtin.ping:\n",
        encoding="utf-8",
    )

    result = run_ansible_lint("-r", str(rules_dir), str(playbook))

    assert result.returncode == RC.VIOLATIONS_FOUND, result
    assert "internal-error" in result.stdout


def test_rule_exception_survives_tag_filtering(app: App) -> None:
    """A rule that raises must be reported even when the run is tag-scoped."""

    class RaisingRule(AnsibleLintRule):
        """Rule that raises inside its match method."""

        id = "raising-rule"
        tags = ["idiom"]

        def match(self, line: str) -> bool:
            """Raise an unexpected exception."""
            msg = "boom"
            raise RuntimeError(msg)

    collection = RulesCollection(app=app)
    collection.register(RaisingRule())

    matches = collection.run(
        Lintable("playbook.yml", content="---\n- foo: bar\n"),
        tags={"idiom"},
    )

    # The exception is reported even though the rule is selected by tag only.
    assert [match.rule.id for match in matches] == ["internal-error"]


def test_raising_custom_rule_fails_tag_scoped_run(tmp_path: Path) -> None:
    """A raising custom rule must fail a run that is limited to its tag."""
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "raising_rule.py").write_text(
        '"""Custom rule that always raises."""\n'
        "from ansiblelint.rules import AnsibleLintRule\n"
        "\n"
        "class RaisingRule(AnsibleLintRule):\n"
        '    """Rule that raises inside matchtask."""\n'
        '    id = "raising-rule"\n'
        '    tags = ["x"]\n'
        "    def matchtask(self, task, file=None):\n"
        '        raise RuntimeError("boom")\n',
        encoding="utf-8",
    )
    playbook = tmp_path / "playbook.yml"
    playbook.write_text(
        "---\n- name: Demo\n  hosts: localhost\n  tasks:\n"
        "    - name: Ping\n      ansible.builtin.ping:\n",
        encoding="utf-8",
    )

    result = run_ansible_lint("-r", str(rules_dir), "--tags", "x", str(playbook))

    assert result.returncode == RC.VIOLATIONS_FOUND, result
    assert "internal-error" in result.stdout


def test_rule_exception_can_be_skipped(tmp_path: Path) -> None:
    """A skipped internal-error finding must not fail the run."""
    rules_dir = tmp_path / "rules"
    rules_dir.mkdir()
    (rules_dir / "raising_rule.py").write_text(
        '"""Custom rule that always raises."""\n'
        "from ansiblelint.rules import AnsibleLintRule\n"
        "\n"
        "class RaisingRule(AnsibleLintRule):\n"
        '    """Rule that raises inside matchtask."""\n'
        '    id = "raising-rule"\n'
        '    tags = ["x"]\n'
        "    def matchtask(self, task, file=None):\n"
        '        raise RuntimeError("boom")\n',
        encoding="utf-8",
    )
    playbook = tmp_path / "playbook.yml"
    playbook.write_text(
        "---\n- name: Demo\n  hosts: localhost\n  tasks:\n"
        "    - name: Ping\n      ansible.builtin.ping:\n",
        encoding="utf-8",
    )

    result = run_ansible_lint(
        "-r",
        str(rules_dir),
        "--tags",
        "x",
        "--skip-list",
        "internal-error",
        str(playbook),
    )

    assert result.returncode == RC.SUCCESS, result
    assert "internal-error" not in result.stdout
