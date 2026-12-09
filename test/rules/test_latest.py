"""Tests for latest rule."""

from pathlib import Path

from ansiblelint.rules import RulesCollection
from ansiblelint.rules.latest import LatestRule
from ansiblelint.runner import Runner


def test_latest_git_update_false(
    empty_rule_collection: RulesCollection,
    tmp_path: Path,
) -> None:
    """Ensure latest[git] does not trigger when update is false."""
    empty_rule_collection.register(LatestRule())
    playbook = tmp_path / "playbook.yml"
    playbook.write_text(
        """---
- name: Test git update false
  hosts: localhost
  tasks:
    - name: Clone repo without updating
      ansible.builtin.git:
        repo: https://github.com/ansible/ansible-lint.git
        dest: /tmp/ansible-lint-test
        version: HEAD
        update: false
""",
        encoding="utf-8",
    )
    runner = Runner(str(playbook), rules=empty_rule_collection)
    assert runner.run() == []


def test_latest_git_update_true(
    empty_rule_collection: RulesCollection,
    tmp_path: Path,
) -> None:
    """Ensure latest[git] triggers when update is true or omitted."""
    empty_rule_collection.register(LatestRule())
    playbook = tmp_path / "playbook.yml"
    playbook.write_text(
        """---
- name: Test git update true
  hosts: localhost
  tasks:
    - name: Clone repo with update true
      ansible.builtin.git:
        repo: https://github.com/ansible/ansible-lint.git
        dest: /tmp/ansible-lint-test
        version: HEAD
        update: true

    - name: Clone repo with default update
      ansible.builtin.git:
        repo: https://github.com/ansible/ansible-lint.git
        dest: /tmp/ansible-lint-test2
        version: HEAD

    - name: Clone repo with templated update
      ansible.builtin.git:
        repo: https://github.com/ansible/ansible-lint.git
        dest: /tmp/ansible-lint-test3
        version: HEAD
        update: "{{ my_update_var }}"
""",
        encoding="utf-8",
    )
    runner = Runner(str(playbook), rules=empty_rule_collection)
    errs = runner.run()
    assert len(errs) == 3
    assert all(err.tag == "latest[git]" for err in errs)
