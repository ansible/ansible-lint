"""Test ability to import playbooks."""

from pathlib import Path

import pytest

from ansiblelint.file_utils import Lintable
from ansiblelint.rules import RulesCollection
from ansiblelint.runner import Runner
from ansiblelint.testing import run_ansible_lint


def test_import_playbook_resolves_distinct_paths(
    tmp_path: Path,
    default_rules_collection: RulesCollection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve both import spellings without letting extra_vars move playbook_dir."""
    subdir = tmp_path / "nested"
    subdir.mkdir()
    first = subdir / "first.yml"
    second = tmp_path / "second.yml"
    for path in (first, second):
        path.write_text("---\n- name: Inner play\n  hosts: localhost\n")
    site = tmp_path / "site.yml"
    site.write_text(
        '---\n- import_playbook: "{{ project_dir }}/first.yml"\n'
        '- ansible.builtin.import_playbook: "{{ playbook_dir }}/second.yml"\n',
    )
    playbook = Lintable(site, kind="playbook")
    runner = Runner(playbook, rules=default_rules_collection)
    monkeypatch.setattr(
        runner.app.options,
        "extra_vars",
        {"project_dir": "nested", "playbook_dir": "nested"},
    )

    children = runner.find_children(playbook)

    assert {child.abspath for child in children} == {first, second}


def test_task_hook_import_playbook(default_rules_collection: RulesCollection) -> None:
    """Assures import_playbook includes are recognized."""
    playbook_path = "examples/playbooks/playbook-parent.yml"
    runner = Runner(playbook_path, rules=default_rules_collection)
    results = runner.run()

    results_text = str(results)
    assert len(runner.lintables) == 2
    assert len(results) == 2
    # Assures we detected the issues from imported playbook
    assert "Commands should not change things" in results_text
    assert "[name]" in results_text
    assert "All tasks should be named" in results_text


def test_import_playbook_from_collection(
    default_rules_collection: RulesCollection,
) -> None:
    """Assures import_playbook from collection."""
    playbook_path = "examples/playbooks/test_import_playbook.yml"
    runner = Runner(playbook_path, rules=default_rules_collection)
    results = runner.run()

    assert len(runner.lintables) == 1
    assert len(results) == 0


def test_import_playbook_invalid(
    default_rules_collection: RulesCollection,
) -> None:
    """Assures import_playbook from collection."""
    playbook_path = "examples/playbooks/test_import_playbook_invalid.yml"
    runner = Runner(playbook_path, rules=default_rules_collection)
    results = runner.run()

    assert len(runner.lintables) == 1
    assert len(results) == 1
    assert results[0].tag == "syntax-check[specific]"
    # ansible-core devel changes line number reported to 4 (better)
    assert results[0].lineno in (2, 4)


def test_import_playbook_extra_vars(tmp_path: Path) -> None:
    """Assure extra_vars reach a playbook imported via import_playbook (#5042)."""
    (tmp_path / ".ansible-lint").write_text("extra_vars:\n  my_host: localhost\n")
    (tmp_path / "inner.yml").write_text(
        '---\n- name: Inner play\n  hosts: "{{ my_host }}"\n  gather_facts: false\n'
        "  tasks:\n    - name: Noop\n      ansible.builtin.debug:\n        msg: hi\n",
    )
    (tmp_path / "outer.yml").write_text(
        "---\n- name: Import inner\n  ansible.builtin.import_playbook: inner.yml\n",
    )

    result = run_ansible_lint("outer.yml", cwd=tmp_path)

    # Without extra_vars propagation, inner.yml fails its syntax check and is
    # silently dropped, leaving only one file processed while the run exits 0.
    assert result.returncode == 0, result.stderr
    assert "2 files processed" in result.stderr
    assert "Failed to load" not in result.stderr


def test_import_playbook_path_templated_with_extra_vars(tmp_path: Path) -> None:
    """Assure extra_vars template import_playbook paths without overriding playbook_dir."""
    (tmp_path / ".ansible-lint").write_text(
        "extra_vars:\n  project_dir: '.'\n  playbook_dir: '/nonexistent'\n"
    )
    (tmp_path / "playbooks").mkdir()
    (tmp_path / "playbooks" / "inner.yml").write_text(
        "---\n- name: Inner play\n  hosts: localhost\n  gather_facts: false\n"
        "  tasks:\n    - name: Noop\n      ansible.builtin.debug:\n        msg: hi\n",
    )
    (tmp_path / "site.yml").write_text(
        "---\n- name: Import inner via extra_vars\n"
        '  ansible.builtin.import_playbook: "{{ project_dir }}/playbooks/inner.yml"\n'
        "- name: Import inner via playbook_dir\n"
        '  ansible.builtin.import_playbook: "{{ playbook_dir }}/playbooks/inner.yml"\n',
    )

    result = run_ansible_lint("site.yml", cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert "2 files processed" in result.stderr
    assert "Failed to find" not in result.stderr


def test_import_playbook_no_extra_vars(tmp_path: Path) -> None:
    """Verify imported playbook needing vars is dropped when no extra_vars configured."""
    # No .ansible-lint config, so no extra_vars
    (tmp_path / "inner.yml").write_text(
        '---\n- name: Inner play\n  hosts: "{{ my_host }}"\n  gather_facts: false\n'
        "  tasks:\n    - name: Noop\n      ansible.builtin.debug:\n        msg: hi\n",
    )
    (tmp_path / "outer.yml").write_text(
        "---\n- name: Import inner\n  ansible.builtin.import_playbook: inner.yml\n",
    )

    result = run_ansible_lint("outer.yml", cwd=tmp_path)

    # Without extra_vars, the imported playbook fails syntax check and is dropped.
    # Only outer.yml is processed.
    assert "1 file" in result.stderr
    assert "Failed to load" in result.stderr


def test_import_playbook_extra_vars_still_fails(tmp_path: Path) -> None:
    """Verify playbooks needing different vars still fail even with extra_vars."""
    # extra_vars has my_host but the inner playbook needs undefined_var
    (tmp_path / ".ansible-lint").write_text("extra_vars:\n  my_host: localhost\n")
    (tmp_path / "inner.yml").write_text(
        '---\n- name: Inner play\n  hosts: "{{ undefined_var }}"\n  gather_facts: false\n'
        "  tasks:\n    - name: Noop\n      ansible.builtin.debug:\n        msg: hi\n",
    )
    (tmp_path / "outer.yml").write_text(
        "---\n- name: Import inner\n  ansible.builtin.import_playbook: inner.yml\n",
    )

    result = run_ansible_lint("outer.yml", cwd=tmp_path)

    # The re-check with extra_vars still fails because undefined_var is not defined.
    assert "Failed to load" in result.stderr
