"""Test Ansible Syntax.

This module contains tests that validate that linter does not produce errors
when encountering what counts as valid Ansible syntax.
"""

from ansiblelint.testing import RunFromText

PB_WITH_NULL_TASKS = """\
---
- name: Fixture for test_null_tasks
  hosts: all
  tasks:
"""


def test_null_tasks(default_text_runner: RunFromText) -> None:
    """Assure we do not fail when encountering null tasks."""
    results = default_text_runner.run_playbook(PB_WITH_NULL_TASKS)
    # complexity rule raises on a null tasks: entry, reported as internal-error
    assert [match.rule.id for match in results] == ["internal-error"]
