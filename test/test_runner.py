"""Tests for runner submodule."""

# Copyright (c) 2013-2014 Will Thames <will@thames.id.au>
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
# THE SOFTWARE.
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from ansiblelint import formatters
from ansiblelint.file_utils import Lintable
from ansiblelint.runner import Runner
from ansiblelint.types import TrustedAsTemplate

if TYPE_CHECKING:
    from ansiblelint.rules import RulesCollection

LOTS_OF_WARNINGS_PLAYBOOK = Path("examples/playbooks/lots_of_warnings.yml").resolve()


@pytest.mark.parametrize(
    ("playbook", "exclude", "length"),
    (
        pytest.param(
            Path("examples/playbooks/nomatchestest.yml"),
            [],
            0,
            id="nomatchestest",
        ),
        pytest.param(Path("examples/playbooks/unicode.yml"), [], 1, id="unicode"),
        pytest.param(
            LOTS_OF_WARNINGS_PLAYBOOK,
            [LOTS_OF_WARNINGS_PLAYBOOK],
            993,
            id="lots_of_warnings",
        ),
        pytest.param(Path("examples/playbooks/become.yml"), [], 0, id="become"),
        pytest.param(
            Path("examples/playbooks/contains_secrets.yml"),
            [],
            0,
            id="contains_secrets",
        ),
    ),
)
def test_runner(
    default_rules_collection: RulesCollection,
    playbook: Path,
    exclude: list[str],
    length: int,
) -> None:
    """Test that runner can go through any corner cases."""
    runner = Runner(playbook, rules=default_rules_collection, exclude_paths=exclude)

    matches = runner.run()

    assert len(matches) == length


def test_runner_exclude_paths(default_rules_collection: RulesCollection) -> None:
    """Test that exclude paths do work."""
    runner = Runner(
        "examples/playbooks/deep/",
        rules=default_rules_collection,
        exclude_paths=["examples/playbooks/deep/empty.yml"],
    )

    matches = runner.run()
    assert len(matches) == 0


@pytest.mark.parametrize(
    "exclude_entry",
    (
        pytest.param("", id="empty"),
        pytest.param("   ", id="whitespace"),
        pytest.param("$ANSIBLE_LINT_EMPTY_EXCLUDE", id="empty-env-var"),
    ),
)
def test_runner_ignores_empty_exclusion(
    default_rules_collection: RulesCollection,
    monkeypatch: pytest.MonkeyPatch,
    exclude_entry: str,
) -> None:
    """Empty or blank-expanding exclusions must not break matching an imported child."""
    monkeypatch.setenv("ANSIBLE_LINT_EMPTY_EXCLUDE", "")
    runner = Runner(
        "examples/playbooks/common-include-1.yml",
        rules=default_rules_collection,
        exclude_paths=[exclude_entry],
    )

    assert runner.exclude_paths == []
    assert len(runner.run()) == 1


def test_exclude_paths_ignores_broken_yaml(
    default_rules_collection: RulesCollection,
    tmp_path: Path,
) -> None:
    """Ensure exclude_paths prevents parsing of invalid YAML files (#4745)."""
    broken_yaml = tmp_path / "secrets.yml"
    broken_yaml.write_text("---\ninvalid: : : : yaml\n", encoding="utf-8")

    runner = Runner(
        broken_yaml,
        rules=default_rules_collection,
        exclude_paths=[str(broken_yaml)],
    )

    results = runner.run()

    assert len(results) == 0


@pytest.mark.parametrize("absolute", (False, True))
def test_runner_exclude_directory_respects_path_boundaries(
    default_rules_collection: RulesCollection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    absolute: bool,
) -> None:
    """Skip tasks under an excluded directory but not a similarly named sibling."""
    monkeypatch.chdir(tmp_path)
    for directory in ("demo", "demo-extra"):
        task_file = tmp_path / "roles" / directory / "tasks" / "main.yml"
        task_file.parent.mkdir(parents=True)
        task_file.write_text(
            "---\n- ansible.builtin.debug:\n    msg: hello\n",
            encoding="utf-8",
        )
    playbook = tmp_path / "site.yml"
    playbook.write_text(
        "---\n"
        "- name: Test exclusion path boundaries\n"
        "  hosts: localhost\n"
        "  gather_facts: false\n"
        "  tasks:\n"
        "    - name: Import excluded tasks\n"
        "      ansible.builtin.import_tasks: roles/demo/tasks/main.yml\n"
        "    - name: Import included tasks\n"
        "      ansible.builtin.import_tasks: roles/demo-extra/tasks/main.yml\n",
        encoding="utf-8",
    )
    exclude = Path("roles/demo")
    if absolute:
        exclude = tmp_path / exclude
    runner = Runner(
        playbook,
        rules=default_rules_collection,
        exclude_paths=[str(exclude)],
        project_dir=str(tmp_path),
    )

    assert [(match.tag, match.lintable.abspath) for match in runner.run()] == [
        ("name[missing]", tmp_path / "roles/demo-extra/tasks/main.yml"),
    ]


def test_exclude_paths_reports_broken_yaml_with_shared_prefix(
    default_rules_collection: RulesCollection,
    tmp_path: Path,
) -> None:
    """Do not hide load failures in a file that shares an excluded file's prefix."""
    excluded_file = tmp_path / "secrets.yml"
    broken_yaml = tmp_path / "secrets.yml.backup.yml"
    for path in (excluded_file, broken_yaml):
        path.write_text("---\ninvalid: : : : yaml\n", encoding="utf-8")
    runner = Runner(
        excluded_file,
        broken_yaml,
        rules=default_rules_collection,
        exclude_paths=[str(excluded_file)],
    )

    assert [(match.tag, match.lintable.abspath) for match in runner.run()] == [
        ("load-failure[yaml]", broken_yaml),
    ]


@pytest.mark.parametrize(
    ("exclude_path"),
    (pytest.param("**/playbooks_globs/*b.yml", id="1"),),
)
def test_runner_exclude_globs(
    default_rules_collection: RulesCollection,
    exclude_path: str,
) -> None:
    """Test that globs work."""
    runner = Runner(
        "examples/playbooks_globs",
        rules=default_rules_collection,
        exclude_paths=[exclude_path],
    )

    matches = runner.run()
    assert len(matches) == 0


@pytest.mark.parametrize(
    ("task_directory", "explicit", "expected_matches"),
    (
        pytest.param("project/tasks", False, 1, id="inside-project"),
        pytest.param("project-shared/tasks", False, 0, id="sibling-with-prefix"),
        pytest.param("shared/tasks", False, 0, id="other-sibling"),
        pytest.param("project-shared/tasks", True, 1, id="explicit-sibling"),
    ),
)
def test_runner_project_directory_boundary(
    default_rules_collection: RulesCollection,
    tmp_path: Path,
    task_directory: str,
    explicit: bool,
    expected_matches: int,
) -> None:
    """Only lint discovered tasks inside the project, or explicit targets."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    task_file = tmp_path / task_directory / "main.yml"
    task_file.parent.mkdir(parents=True)
    task_file.write_text(
        "---\n- ansible.builtin.debug:\n    msg: hello\n",
        encoding="utf-8",
    )
    playbook = project_dir / "playbook.yml"
    playbook.write_text(
        "---\n"
        "- name: Test project directory boundary\n"
        "  hosts: localhost\n"
        "  gather_facts: false\n"
        "  tasks:\n"
        "    - name: Import tasks\n"
        "      ansible.builtin.import_tasks: "
        f"../{task_file.relative_to(tmp_path).as_posix()}\n",
        encoding="utf-8",
    )

    runner = Runner(
        task_file if explicit else playbook,
        rules=default_rules_collection,
        project_dir=str(project_dir),
    )
    matches = runner.run()

    assert [match.tag for match in matches] == ["name[missing]"] * expected_matches


def test_is_excluded_skips_runtime_cache_dir(
    default_rules_collection: RulesCollection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Files under the runtime cache dir must never be lint targets (#5186).

    When running in isolated mode, the cache dir used to stage
    galaxy-installed/expanded third-party roles and collections can live
    inside the project directory (e.g. ``<project_dir>/.ansible``), so it is
    not excluded by the "outside of project dir" check alone. Regression
    test for https://github.com/ansible/ansible-lint/issues/5186 where such
    third-party role files were incorrectly reported as lint violations.
    """
    cache_dir = tmp_path / ".ansible"
    role_file = (
        cache_dir
        / "collections"
        / "ansible_collections"
        / "example"
        / "collection"
        / "roles"
        / "myrole"
        / "tasks"
        / "main.yml"
    )
    role_file.parent.mkdir(parents=True)
    role_file.write_text("---\n- command: echo hello\n", encoding="utf-8")

    own_file = tmp_path / "playbook.yml"
    own_file.write_text("---\n- hosts: localhost\n  tasks: []\n", encoding="utf-8")

    # A sibling directory whose name happens to share the cache dir's string
    # prefix (".ansible-backup" starts with ".ansible") must not be treated
    # as part of the cache dir by a naive string-prefix check.
    sibling_file = tmp_path / ".ansible-backup" / "role.yml"
    sibling_file.parent.mkdir(parents=True)
    sibling_file.write_text("---\n- hosts: localhost\n  tasks: []\n", encoding="utf-8")

    runner = Runner(rules=default_rules_collection)
    monkeypatch.setattr(runner.app.options, "cache_dir", cache_dir)

    assert runner.is_excluded(Lintable(role_file)) is True
    assert runner.is_excluded(Lintable(own_file)) is False
    assert runner.is_excluded(Lintable(sibling_file)) is False

    explicit = Lintable(role_file)
    explicit.explicit = True
    assert runner.is_excluded(explicit) is False

    cache_link = tmp_path / "cache-link"
    cache_link.symlink_to(cache_dir, target_is_directory=True)
    monkeypatch.setattr(runner.app.options, "cache_dir", cache_link)
    assert runner.is_excluded(Lintable(role_file)) is True

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runner.app.options, "cache_dir", Path(".ansible"))
    assert runner.is_excluded(Lintable(role_file)) is True
    assert (
        runner.is_excluded(Lintable(cache_link / role_file.relative_to(cache_dir)))
        is True
    )
    assert runner.is_excluded(Lintable(sibling_file)) is False


@pytest.mark.parametrize(
    ("formatter_cls"),
    (
        pytest.param(formatters.Formatter, id="Formatter-plain"),
        pytest.param(formatters.PEP8Formatter, id="PEP8Formatter-colored"),
        pytest.param(formatters.QuietFormatter, id="QuietFormatter-colored"),
        pytest.param(formatters.Formatter, id="Formatter-colored"),
    ),
)
def test_runner_unicode_format(
    default_rules_collection: RulesCollection,
    formatter_cls: type[formatters.BaseFormatter[Any]],
) -> None:
    """Check that all formatters are unicode-friendly."""
    formatter = formatter_cls(Path.cwd(), display_relative_path=True)
    runner = Runner(
        Lintable("examples/playbooks/unicode.yml", kind="playbook"),
        rules=default_rules_collection,
    )

    matches = runner.run()

    formatter.apply(matches[0])


@pytest.mark.parametrize(
    "directory_name",
    (
        pytest.param(Path("test/fixtures/verbosity-tests"), id="rel"),
        pytest.param(Path("test/fixtures/verbosity-tests").resolve(), id="abs"),
    ),
)
def test_runner_with_directory(
    default_rules_collection: RulesCollection,
    directory_name: Path,
) -> None:
    """Check that runner detects a directory as role."""
    runner = Runner(directory_name, rules=default_rules_collection)

    expected = Lintable(name=directory_name, kind="role")
    assert expected in runner.lintables


def test_files_not_scanned_twice(default_rules_collection: RulesCollection) -> None:
    """Ensure that lintables aren't double-checked."""
    checked_files: set[Lintable] = set()

    filename = Path("examples/playbooks/common-include-1.yml").resolve()
    runner = Runner(
        filename,
        rules=default_rules_collection,
        verbosity=0,
        checked_files=checked_files,
    )
    run1 = runner.run()
    assert len(runner.checked_files) == 2
    assert len(run1) == 1

    filename = Path("examples/playbooks/common-include-2.yml").resolve()
    runner = Runner(
        str(filename),
        rules=default_rules_collection,
        verbosity=0,
        checked_files=checked_files,
    )
    run2 = runner.run()
    assert len(runner.checked_files) == 3
    # this second run should return 0 because the included filed was already
    # processed and added to checked_files, which acts like a bypass list.
    assert len(run2) == 0


@pytest.mark.parametrize(
    ("filename", "failures", "checked_files_no"),
    (
        pytest.param(
            "examples/playbooks/common-include-wrong-syntax.yml",
            1,
            1,
            id="1",
        ),
        pytest.param(
            "examples/playbooks/common-include-wrong-syntax2.yml",
            1,
            1,
            id="2",
        ),
        pytest.param(
            "examples/playbooks/common-include-wrong-syntax3.yml",
            0,
            2,
            id="3",
        ),
    ),
)
def test_include_wrong_syntax(
    filename: str,
    failures: int,
    checked_files_no: int,
    default_rules_collection: RulesCollection,
) -> None:
    """Ensure that lintables aren't double-checked."""
    checked_files: set[Lintable] = set()

    path = Path(filename).resolve()
    runner = Runner(
        path,
        rules=default_rules_collection,
        verbosity=0,
        checked_files=checked_files,
    )
    result = runner.run()
    assert len(runner.checked_files) == checked_files_no
    assert len(result) == failures, result
    for item in result:
        assert item.tag == "syntax-check[no-file]"


def test_runner_not_found(default_rules_collection: RulesCollection) -> None:
    """Ensure that lintables aren't double-checked."""
    checked_files: set[Lintable] = set()

    filename = Path("this/folder/does/not/exist").resolve()
    runner = Runner(
        filename,
        rules=default_rules_collection,
        verbosity=0,
        checked_files=checked_files,
    )
    result = runner.run()
    assert len(runner.checked_files) == 1
    assert len(result) == 1
    assert result[0].tag == "load-failure[not-found]"


def test_runner_load_failure_yaml(default_rules_collection: RulesCollection) -> None:
    """Ensure load-failure[yaml] work as expected."""
    checked_files: set[Lintable] = set()

    filename = Path("examples/broken/load-failure-invalid.yml").resolve()
    runner = Runner(
        filename,
        rules=default_rules_collection,
        verbosity=0,
        checked_files=checked_files,
    )
    result = runner.run()
    assert len(runner.checked_files) == 1
    assert len(result) == 1
    assert result[0].tag == "load-failure[yaml]"
    assert result[0].lineno == 5
    assert result[0].column == 1


def test_runner_tmp_file(
    tmp_path: Path,
    default_rules_collection: RulesCollection,
) -> None:
    """Ensure we do not ignore an explicit temporary file from linting."""
    # https://github.com/ansible/ansible-lint/issues/2628
    filename = tmp_path / "playbook.yml"
    filename.write_text("---\n")
    runner = Runner(
        filename,
        rules=default_rules_collection,
        verbosity=0,
    )
    result = runner.run()
    assert len(result) == 1
    assert result[0].tag == "syntax-check[empty-playbook]"


def test_with_full_path(default_rules_collection: RulesCollection) -> None:
    """Ensure that lintables include file path starting from home directory."""
    filename = Path("examples/playbooks/deep").absolute()
    runner = Runner(
        filename,
        rules=default_rules_collection,
        verbosity=0,
    )
    result = runner.run()
    assert len(result) == 1
    assert result[0].tag == "name[casing]"


def test_build_load_failure_match_empty_args(
    default_rules_collection: RulesCollection,
) -> None:
    """Empty exception args and missing exc must be handled safely."""
    from yaml.scanner import ScannerError

    from ansiblelint.constants import States

    runner = Runner(
        "examples/playbooks/become.yml",
        rules=default_rules_collection,
    )
    lintable = Lintable("broken.yml", content=":")
    lintable.exc = Exception("boom")
    cause = ScannerError("while scanning", None, "problem", None)
    lintable.exc.__cause__ = cause

    match = runner._build_load_failure_match(lintable)  # ruff:ignore[private-member-access]
    assert match.rule.id == "load-failure"
    assert match.tag.startswith("load-failure[")
    assert match.message == "boom"

    lintable.exc = None
    with pytest.raises(RuntimeError, match=r"Expected lintable\.exc"):
        runner._build_load_failure_match(lintable)  # ruff:ignore[private-member-access]

    lintable.state = States.LOAD_FAILED
    lintable.exc = Exception("still broken")
    matches: list[Any] = []
    assert runner._process_load_error_lintable(lintable, matches) is False  # ruff:ignore[private-member-access]
    assert len(matches) == 1
    assert lintable.stop_processing is True

    assert (
        runner._is_lintable_excluded_by_paths(  # ruff:ignore[private-member-access]
            Lintable("examples/playbooks/become.yml"),
        )
        is False
    )


def test_map_syntax_check_workers(
    default_rules_collection: RulesCollection,
) -> None:
    """Syntax check workers must map over all files."""
    runner = Runner(
        "examples/playbooks/become.yml",
        rules=default_rules_collection,
    )
    files = [
        Lintable("examples/playbooks/become.yml"),
        Lintable("examples/playbooks/valid.yml"),
    ]
    results = runner._map_syntax_check_workers(  # ruff:ignore[private-member-access]
        lambda lintable: [lintable.path.name],
        files,
    )
    assert results == [["become.yml"], ["valid.yml"]]


def test_templated_include_not_traversed(
    default_rules_collection: RulesCollection,
) -> None:
    """Ensure that an include with a Jinja file name is not traversed."""
    runner = Runner(
        "examples/playbooks/include-tasks-jinja-name.yml",
        rules=default_rules_collection,
    )
    matches = runner.run()
    # A file that fails to load is still listed in checked_files.
    assert not [match for match in matches if match.rule.id == "load-failure"]
    names = {lintable.path.name for lintable in runner.checked_files}
    expected = {"include-tasks-jinja-name.yml"}
    if TrustedAsTemplate is None:
        # ansible-core < 2.19 renders the file name, so the child is found.
        expected.add("included-with-lint.yml")
    assert names == expected
