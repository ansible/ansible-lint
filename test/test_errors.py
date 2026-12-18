"""Test ansiblelint.errors."""

import pytest

from ansiblelint._internal.rules import LoadingFailureRule, WarningRule
from ansiblelint.errors import MatchError


def test_matcherror() -> None:
    """."""
    match = MatchError("foo", lineno=1, column=2)
    with pytest.raises(TypeError):
        assert match <= 0

    assert match != 0

    assert match.position == "1:2"

    match2 = MatchError("foo", lineno=1)
    assert match2.position == "1"

    # str and repr are for the moment the same
    assert str(match) == repr(match)

    # tests implicit level: the default rule is internal-error, which
    # is not configurable and always an error
    assert match.level == "error"


def test_internal_rule_levels() -> None:
    """Internal rules are errors, except for the warning rule."""
    assert MatchError(rule=LoadingFailureRule()).level == "error"
    assert MatchError(rule=WarningRule()).level == "warning"
    assert MatchError(rule=LoadingFailureRule(), ignored=True).level == "warning"
