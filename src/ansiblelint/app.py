"""Application."""

from __future__ import annotations

import contextlib
import copy
import itertools
import logging
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ansible_compat.runtime import Runtime

from ansiblelint import formatters
from ansiblelint._mockings import _perform_mockings
from ansiblelint.config import (
    PROFILES,
    Options,
    get_version_warning,
    has_custom_ansible_env,
)
from ansiblelint.config import options as default_options
from ansiblelint.constants import RC, RULE_DOC_URL
from ansiblelint.loaders import IGNORE_FILE
from ansiblelint.output import console, console_stderr, render_yaml
from ansiblelint.requirements import Reqs
from ansiblelint.stats import SummarizedResults, TagStats

if TYPE_CHECKING:
    from collections.abc import Generator

    from ansiblelint._internal.rules import BaseRule
    from ansiblelint.errors import MatchError
    from ansiblelint.file_utils import Lintable
    from ansiblelint.runner import LintResult


_logger = logging.getLogger(__package__)
_CACHED_APP: App | None = None


@contextlib.contextmanager
def _suppress_config_load_deprecations() -> Generator[None, None, None]:
    """Mute Ansible deprecation warnings emitted while the runtime loads config.

    ansible-compat runs ``ansible-config dump`` while creating the runtime.
    Starting with ansible-core 2.22 that command inspects the metadata of every
    builtin plugin and reports deprecation warnings for plugins that
    ansible-lint never uses, such as the ``oneline`` and ``tree`` callbacks.
    Users can still enable those warnings by setting
    ``ANSIBLE_DEPRECATION_WARNINGS`` themselves.

    https://github.com/ansible/ansible-lint/issues/5239
    """
    env_var = "ANSIBLE_DEPRECATION_WARNINGS"
    if env_var in os.environ:
        yield
        return
    os.environ[env_var] = "False"
    try:
        yield
    finally:
        # Do not undo a value that something else set while we were running
        if os.environ.get(env_var) == "False":
            del os.environ[env_var]


class App:
    """App class represents an execution of the linter."""

    def __init__(self, options: Options):
        """Construct app run based on already loaded configuration."""
        if options.profile:
            options.skip_list.extend(PROFILES[options.profile].get("skip_list", []))
        options.skip_list = _sanitize_list_options(options.skip_list)
        options.warn_list = _sanitize_list_options(options.warn_list)

        self.options = options

        formatter_factory = choose_formatter_factory(options)
        self.formatter = formatter_factory(options.cwd, options.display_relative_path)

        # Capture the environment before muting config-load deprecation
        # warnings, otherwise the temporary value would leak into the
        # environment used by later Runtime subprocesses
        runtime_environ = os.environ.copy()
        with _suppress_config_load_deprecations():
            self.runtime = Runtime(
                project_dir=Path(options.project_dir),
                isolated=not options.offline and not has_custom_ansible_env(),
                require_module=True,
                verbosity=options.verbosity,
                environ=runtime_environ,
            )
        self.reqs = Reqs("ansible-lint")
        package = "ansible-core"
        if not self.reqs.matches(
            package,
            str(self.runtime.version),
        ):  # pragma: no cover
            msg = f"ansible-lint requires {package}{','.join(str(x) for x in self.reqs[package])} and current version is {self.runtime.version}"
            _logger.error(msg)
            sys.exit(RC.INVALID_CONFIG)

        # pylint: disable=import-outside-toplevel
        from ansiblelint.yaml_utils import load_yamllint_config

        self.yamllint_config = load_yamllint_config(options.yamllint_file)

        # Playbooks that passed the syntax-check phase, so resolving an
        # import_playbook does not run the same syntax check again.
        self.syntax_check_passed: set[Path] = set()

    def render_matches(self, matches: list[MatchError]) -> None:
        """Display given matches (if they are not fixed)."""
        matches = [match for match in matches if not match.fixed]

        if isinstance(
            self.formatter,
            formatters.CodeclimateJSONFormatter | formatters.SarifFormatter,
        ):
            # If formatter CodeclimateJSONFormatter or SarifFormatter is chosen,
            # then print only the matches in JSON
            console.print(
                self.formatter.format_result(matches),
            )
            return

        ignored_matches = [match for match in matches if match.ignored]
        fatal_matches = [match for match in matches if not match.ignored]
        # Displayed ignored matches first
        if ignored_matches:
            _logger.warning(
                "Listing %s violation(s) marked as ignored, likely already known",
                len(ignored_matches),
            )
            for match in ignored_matches:
                if match.ignored:
                    console.print(self.formatter.apply(match))
        if fatal_matches:
            _logger.warning(
                "Listing %s violation(s) that are fatal",
                len(fatal_matches),
            )
            for match in fatal_matches:
                if not match.ignored:
                    console.print(self.formatter.apply(match))

        # If run under GitHub Actions we also want to emit output recognized by it.
        if (
            os.getenv("GITHUB_ACTIONS") == "true"
            and os.getenv("GITHUB_WORKFLOW")
            and os.getenv("GITHUB_ACTIONS_TEST", "false") == "false"
        ):
            _logger.info(
                "GitHub Actions environment detected, adding annotations output...",
            )
            formatter = formatters.AnnotationsFormatter(self.options.cwd, True)
            for match in itertools.chain(fatal_matches, ignored_matches):
                console_stderr.print(
                    formatter.apply(match),
                )

        # If sarif_file is set, we also dump the results to a sarif file.
        if self.options.sarif_file:
            sarif = formatters.SarifFormatter(self.options.cwd, True)
            json = sarif.format_result(matches)
            # Somehow, this gets set as an AnsibleUnicode under unclear circumstances. Force it to be a Path
            sarif_file = Path(self.options.sarif_file)
            sarif_file.write_text(
                json,
                encoding="utf-8",
            )

    def count_results(self, matches: list[MatchError]) -> SummarizedResults:
        """Count failures and warnings in matches."""
        result = SummarizedResults()

        for match in matches:
            # any ignores match counts as a warning
            if match.ignored:
                result.warnings += 1
                continue
            # tag can include a sub-rule id: `yaml[document-start]`
            # rule.id is the generic rule id: `yaml`
            # *rule.tags is the list of the rule's tags (categories): `style`
            if match.tag not in result.tag_stats:
                result.tag_stats[match.tag] = TagStats(
                    tag=match.tag,
                    count=1,
                    associated_tags=match.rule.tags,
                )
            else:
                result.tag_stats[match.tag].count += 1

            if {match.tag, match.rule.id, *match.rule.tags}.isdisjoint(
                self.options.warn_list,
            ):
                # not in warn_list
                if match.fixed:
                    result.fixed_failures += 1
                else:
                    result.failures += 1
            else:
                result.tag_stats[match.tag].warning = True
                if match.fixed:
                    result.fixed_warnings += 1
                else:
                    result.warnings += 1
        return result

    @staticmethod
    def count_lintables(files: set[Lintable]) -> tuple[int, int, int]:
        """Count total and modified files."""
        files_count = len(files)
        linted_files_count = len([file for file in files if file.kind])
        changed_files_count = len([file for file in files if file.updated])
        return files_count, linted_files_count, changed_files_count

    @staticmethod
    def _get_matched_skippable_rules(
        matches: list[MatchError],
    ) -> dict[str, BaseRule]:
        """Extract the list of matched rules, if skippable, from the list of matches."""
        matches_unignored = [match for match in matches if not match.ignored]
        # match.tag is more specialized than match.rule.id
        matched_rules = {
            match.tag or match.rule.id: match.rule for match in matches_unignored
        }
        # remove unskippable rules from the list
        for rule_id in list(matched_rules.keys()):
            if "unskippable" in matched_rules[rule_id].tags:
                matched_rules.pop(rule_id)
        return matched_rules

    def report_outcome(
        self,
        result: LintResult,
        *,
        mark_as_success: bool = False,
    ) -> int:
        """Display information about how to skip found rules.

        Returns exit code:
          - 0: when no errors were found
          - 2: if errors were found
          - 8: if all errors were fixed automatically
        """
        msg = ""

        summary = self.count_results(result.matches)
        files_count, linted_files_count, changed_files_count = self.count_lintables(
            result.files
        )

        matched_rules = self._get_matched_skippable_rules(result.matches)

        if matched_rules and self.options.generate_ignore:
            # ANSIBLE_LINT_IGNORE_FILE environment variable overrides default
            # dumping location in linter and is not documented or supported. We
            # use this only for testing purposes.
            ignore_file_path = Path(
                os.environ.get("ANSIBLE_LINT_IGNORE_FILE", IGNORE_FILE.default),
            )
            console_stderr.print(f"Writing ignore file to {ignore_file_path}")
            lines: set[str] = set()
            lines.update(f"{rule.filename} {rule.tag}\n" for rule in result.matches)
            with ignore_file_path.open("w", encoding="utf-8") as ignore_file:
                ignore_file.write(
                    "# This file contains ignores rule violations for ansible-lint\n",
                )
                ignore_file.writelines(sorted(lines))
        elif matched_rules and not self.options.quiet:
            console_stderr.print(
                "Read [link=https://docs.ansible.com/projects/lint/configuring/#ignoring-rules-for-entire-files]documentation[/link] for instructions on how to ignore specific rule violations.",
            )

        # Do not deprecate the old tags just yet. Why? Because it is not currently feasible
        # to migrate old tags to new tags. There are a lot of things out there that still
        # use ansible-lint 4 (for example, Ansible Galaxy and Automation Hub imports). If we
        # replace the old tags, those tools will report warnings. If we do not replace them,
        # ansible-lint 5 will report warnings.
        #
        # We can do the deprecation once the ecosystem caught up at least a bit.
        # for k, v in used_old_tags.items():
        #     _logger.warning(
        #         "error in the future.",
        #         k,
        #         v,

        if self.options.write_list and "yaml" in self.options.skip_list:
            _logger.warning(
                "You specified '--fix', but no files can be modified "
                "because 'yaml' is in 'skip_list'.",
            )

        if mark_as_success and summary.failures:
            mark_as_success = False

        if not self.options.quiet:
            console_stderr.print(render_yaml(msg))
            self.report_summary(
                summary,
                changed_files_count,
                linted_files_count,
                files_count,
                is_success=mark_as_success,
            )
        if not summary.failures and changed_files_count > 0:
            return RC.FIXED_VIOLATIONS
        if mark_as_success:
            if not files_count:
                # success without any file being analyzed is reported as failure
                # to match match, preventing accidents where linter was running
                # not doing anything due to misconfiguration.
                _logger.critical(
                    "Linter finished without analyzing any file, check configuration and arguments given.",
                )
                return RC.NO_FILES_MATCHED
            return RC.SUCCESS
        return RC.VIOLATIONS_FOUND

    def report_summary(  # pylint: disable=too-many-locals # ruff:ignore[complex-structure]
        self,
        summary: SummarizedResults,
        changed_files_count: int,
        linted_files_count: int,
        files_count: int,
        is_success: bool,
    ) -> None:
        """Report match and file counts."""
        # sort the stats by profiles
        idx = 0
        rule_order = {}

        for profile, profile_config in PROFILES.items():
            for rule in profile_config["rules"]:
                rule_order[rule] = (idx, profile)
                idx += 1
        _logger.debug("Determined rule-profile order: %s", rule_order)
        failed_profiles = set()
        for tag, tag_stats in summary.tag_stats.items():
            if tag in rule_order:
                tag_stats.order, tag_stats.profile = rule_order.get(tag, (idx, ""))
            elif "[" in tag:
                tag_stats.order, tag_stats.profile = rule_order.get(
                    tag.split("[")[0],
                    (idx, ""),
                )
            if tag_stats.profile:
                failed_profiles.add(tag_stats.profile)
        summary.sort()

        if changed_files_count:
            file_word = "file" if changed_files_count == 1 else "files"
            console_stderr.print(f"Modified {changed_files_count} {file_word}.")

        # determine which profile passed
        summary.passed_profile = ""
        passed_profile_count = 0
        for profile in PROFILES:
            if profile in failed_profiles:
                break
            if profile != summary.passed_profile:
                summary.passed_profile = profile
                passed_profile_count += 1

        stars = ""
        if summary.tag_stats:
            table = "# Rule Violation Summary\n\n"
            for tag, stats in summary.tag_stats.items():
                table += f"{stats.count:3} [link={RULE_DOC_URL}]{tag.split('[')[0]}[/link] [dim]profile:{profile} tags:{','.join(stats.associated_tags)}[/]\n"
            rating = 5 - (len(PROFILES.keys()) - passed_profile_count)
            if 0 < rating < 6:
                stars = f" Rating: {rating}/5 star"

            console_stderr.print(table, file=sys.stderr)

        msg = "[success]Passed[/]" if is_success else "[failed][bold]Failed[/][/]"

        msg += f": {summary.failures} failure(s), {summary.warnings} warning(s)"
        if summary.fixed:
            msg += f", and fixed {summary.fixed} issue(s)"
        msg += f" in {linted_files_count} files processed of {files_count} encountered."

        # Now we add some information about required and passed profile
        if self.options.profile:
            msg += f" Profile '{self.options.profile}' was required"
            if summary.passed_profile:
                if summary.passed_profile == self.options.profile:
                    msg += ", and it passed."
                else:
                    msg += f", but '{summary.passed_profile}' profile passed."
            else:
                msg += "."
        elif summary.passed_profile:
            msg += f" Last profile that met the validation criteria was '{summary.passed_profile}'."

        if stars:
            msg += stars

        # on offline mode and when run under pre-commit we do not want to
        # check for updates.
        if not self.options.offline and os.environ.get("PRE_COMMIT", "0") != "1":
            version_warning = get_version_warning()
            if version_warning:
                msg += f"\n{version_warning}"

        console_stderr.print(msg)


def choose_formatter_factory(
    options_list: Options,
) -> type[formatters.BaseFormatter[Any]]:
    """Select an output formatter based on the incoming command line arguments."""
    r: type[formatters.BaseFormatter[Any]] = formatters.Formatter
    if options_list.format == "quiet":
        r = formatters.QuietFormatter
    elif options_list.format in ("json", "codeclimate"):
        r = formatters.CodeclimateJSONFormatter
    elif options_list.format == "sarif":
        r = formatters.SarifFormatter
    elif options_list.format == "pep8":
        r = formatters.PEP8Formatter
    return r


def _sanitize_list_options(tag_list: list[str]) -> list[str]:
    """Normalize list options."""
    # expand comma separated entries
    tags = set()
    for tag in tag_list:
        tags.update(str(tag).split(","))
    # remove duplicates, and return as sorted list
    return sorted(set(tags))


def _add_collections_path_if_needed(
    options: Options,
    collections_paths: list[str],
) -> None:
    """Append mock collections path as a fallback when collection mocks exist.

    Mocks are appended (not prepended) so installed collections take precedence
    over empty ansible-lint stubs during plugin resolution and args validation.
    """
    if options.has_collection_mocks():
        mock_path = options.mock_collections_path
        if mock_path and str(mock_path) not in collections_paths:
            collections_paths.append(str(mock_path))


def _add_module_path_if_needed(
    options: Options,
    module_paths: list[str],
) -> None:
    """Append plain mock modules path as a fallback when module mocks exist."""
    if options.mock_modules_path and any(
        len(module_name.split(".")) < 3 for module_name in options.mock_modules
    ):
        mock_path = str(options.mock_modules_path)
        if mock_path not in module_paths:
            module_paths.append(mock_path)


def _add_roles_path_if_needed(
    options: Options,
    roles_paths: list[str],
) -> None:
    """Add plain mock roles path to roles_paths if plain-name role mocks exist.

    Mirrors _add_module_path_if_needed / _add_collections_path_if_needed:
    injecting the mock roles path into the search path must not depend on the
    runtime's `isolated` setting (which --offline turns off), only on whether
    _perform_mockings() actually materialized any plain-name role mocks there.
    """
    if options.mock_roles_path and options.has_plain_role_mocks():
        mock_path = str(options.mock_roles_path)
        if mock_path not in roles_paths:
            roles_paths.insert(0, mock_path)


def _update_path_env(
    env: dict[str, str],
    varname: str,
    paths: list[str],
) -> None:
    """Prepend path entries to an environment variable without duplicates."""
    if not paths:
        return
    current = env.get(varname, "")
    values = [*paths, *(current.split(os.pathsep) if current else [])]
    env[varname] = os.pathsep.join(dict.fromkeys(values))


def _ensure_cache_collections_first(app: App) -> None:
    """Ensure the runtime cache collections directory is first in collections_paths."""
    if not app.runtime.cache_dir or app.runtime.config.collections_paths is None:
        return
    target_dir = str(app.runtime.cache_dir / "collections")
    if target_dir in app.runtime.config.collections_paths:
        app.runtime.config.collections_paths.remove(target_dir)
    app.runtime.config.collections_paths.insert(0, target_dir)


def get_app(*, offline: bool | None = None, cached: bool = False) -> App:
    """Return the application instance, caching the return value."""
    # Avoids ever running the app initialization twice if cached argument
    # is mentioned.
    # pylint: disable=global-statement
    global _CACHED_APP
    if cached:
        if offline is not None:
            msg = (
                "get_app should never be called with other arguments when cached=True."
            )
            raise RuntimeError(msg)
        if cached and _CACHED_APP is not None:
            return _CACHED_APP

    if offline is None:
        offline = default_options.offline

    if default_options.offline != offline:
        options = copy.deepcopy(default_options)
        options.offline = offline
    else:
        options = default_options

    app = App(options=options)
    if cached:
        _CACHED_APP = app
    # Make linter use the cache dir from compat
    options.cache_dir = app.runtime.cache_dir

    role_name_check = 0
    if "role-name" in app.options.warn_list:
        role_name_check = 1
    elif "role-name" in app.options.skip_list:
        role_name_check = 2

    # mocking must happen before prepare_environment or galaxy install might
    # fail.
    _perform_mockings(options=app.options)

    # https://github.com/ansible/ansible-lint/issues/4973
    _add_collections_path_if_needed(app.options, app.runtime.config.collections_paths)
    default_module_paths = app.runtime.config.default_module_path
    module_paths = default_module_paths.copy()
    _add_module_path_if_needed(app.options, module_paths)
    if module_paths != default_module_paths:
        _update_path_env(app.runtime.environ, "ANSIBLE_LIBRARY", module_paths)

    default_role_paths = list(app.runtime.config.default_roles_path)
    role_paths = default_role_paths.copy()
    _add_roles_path_if_needed(app.options, role_paths)
    if role_paths != default_role_paths:
        _update_path_env(app.runtime.environ, "ANSIBLE_ROLES_PATH", role_paths)

    _ensure_cache_collections_first(app)

    app.runtime.prepare_environment(
        install_local=(not offline),
        offline=offline,
        role_name_check=role_name_check,
    )

    # Enable plugin loader now that collections are installed
    app.runtime.enable_plugin_loader()

    return app
