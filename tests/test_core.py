"""Tests for the functional API."""

from pathlib import Path
from textwrap import dedent

import pytest

from pytest_partition_check import (
    NestedPytestError,
    PartitionError,
    PatternValidationError,
    check_partition,
    collect_node_ids,
)


def _suite(*, pytester: pytest.Pytester) -> Path:
    """Create and return a small test suite root."""
    _ = pytester.makepyfile(
        test_alpha="""
        def test_one():
            pass

        def test_two():
            pass
        """,
        test_beta="""
        def test_three():
            pass
        """,
    )
    return pytester.path


def test_collect_node_ids(*, pytester: pytest.Pytester) -> None:
    """The collector returns node IDs for a pattern."""
    root = _suite(pytester=pytester)
    assert collect_node_ids(pattern="test_alpha.py", rootdir=root) == {
        "test_alpha.py::test_one",
        "test_alpha.py::test_two",
    }


def test_good_partition(*, pytester: pytest.Pytester) -> None:
    """A valid partition does not raise an exception."""
    root = _suite(pytester=pytester)
    check_partition(patterns=("test_alpha.py", "test_beta.py"), rootdir=root)


def test_all_partition_problems(*, pytester: pytest.Pytester) -> None:
    """Every partition problem is reported together and structurally."""
    root = _suite(pytester=pytester)
    with pytest.raises(expected_exception=PartitionError) as raised:
        check_partition(
            patterns=(
                "test_alpha.py::test_missing",
                "test_alpha.py",
                "test_alpha.py::test_one",
            ),
            rootdir=root,
        )
    error = raised.value
    assert error.unmatched_patterns == {"test_alpha.py::test_missing"}
    assert error.overlapping == {
        "test_alpha.py::test_one": {
            "test_alpha.py",
            "test_alpha.py::test_one",
        }
    }
    assert error.uncollected == {"test_beta.py::test_three"}
    assert str(object=error) == dedent(
        text="""\
            Patterns that matched no tests:
              test_alpha.py::test_missing
            Tests collected by more than one pattern:
              test_alpha.py::test_one: test_alpha.py, test_alpha.py::test_one
            Tests in the full suite that no pattern collects:
              test_beta.py::test_three"""
    )


def test_extra_args_apply_post_deselection(
    *, pytester: pytest.Pytester
) -> None:
    """Extra arguments affect the final post-deselection item list."""
    root = _suite(pytester=pytester)
    assert collect_node_ids(
        pattern=".",
        rootdir=root,
        extra_args=("--deselect=test_alpha.py::test_one",),
    ) == {"test_alpha.py::test_two", "test_beta.py::test_three"}


def test_disable_plugins_is_honoured(*, pytester: pytest.Pytester) -> None:
    """Callers can disable a plugin that would break collection."""
    root = _suite(pytester=pytester)
    _ = pytester.makeconftest(
        source="""
        def pytest_collection_modifyitems(config, items):
            if config.pluginmanager.hasplugin("break_collection"):
                raise RuntimeError("plugin remained active")
        """
    )
    assert (
        len(
            collect_node_ids(
                pattern=".",
                rootdir=root,
                disable_plugins=("break_collection",),
            )
        )
        > 0
    )


def test_internal_error_is_loud(*, pytester: pytest.Pytester) -> None:
    """An internal collection error is not treated as no tests."""
    root = _suite(pytester=pytester)
    _ = pytester.makeconftest(
        source="""
        def pytest_collection(session):
            raise RuntimeError("broken collection")
        """
    )
    with pytest.raises(
        expected_exception=NestedPytestError, match="INTERNAL_ERROR"
    ):
        _ = collect_node_ids(pattern=".", rootdir=root)


def test_pytest_split_is_disabled_by_default(
    *, pytester: pytest.Pytester
) -> None:
    """Active pytest-split configuration cannot truncate nested collection."""
    root = _suite(pytester=pytester)
    _ = pytester.makeini(source="[pytest]\naddopts = --splits 2 --group 1\n")
    assert collect_node_ids(pattern=".", rootdir=root) == {
        "test_alpha.py::test_one",
        "test_alpha.py::test_two",
        "test_beta.py::test_three",
    }


def test_unresolved_rootdir_matches_partition(
    *, pytester: pytest.Pytester
) -> None:
    """Resolving rootdir keeps per-pattern and full-suite node IDs aligned."""
    root = _suite(pytester=pytester)
    unresolved = Path(str(object=root))
    check_partition(
        patterns=(
            "test_alpha.py::test_one",
            "test_alpha.py::test_two",
            "test_beta.py",
        ),
        rootdir=unresolved,
    )


def test_missing_rootdir_raises_value_error(*, tmp_path: Path) -> None:
    """A non-existent rootdir fails before nested collection."""
    missing = tmp_path / "does-not-exist"
    with pytest.raises(
        expected_exception=PatternValidationError, match="rootdir"
    ):
        _ = collect_node_ids(pattern="test_a.py", rootdir=missing)


def test_full_suite_respects_testpaths(*, pytester: pytest.Pytester) -> None:
    """Omitting a path argument for the full suite honours testpaths."""
    _ = pytester.makepyfile(
        **{
            "tests/test_inside": "def test_inside():\n    pass\n",
            "test_outside": "def test_outside():\n    pass\n",
        }
    )
    _ = pytester.makefile(".ini", pytest="[pytest]\ntestpaths = tests\n")
    root = pytester.path
    assert collect_node_ids(pattern=None, rootdir=root) == {
        "tests/test_inside.py::test_inside",
    }
    check_partition(patterns=("tests/test_inside.py",), rootdir=root)


def test_selector_without_path_prefix(*, pytester: pytest.Pytester) -> None:
    """A ``::name`` selector without a path prefix is left unchanged."""
    root = _suite(pytester=pytester)
    assert collect_node_ids(pattern="::test_one", rootdir=root) == frozenset()


def test_empty_patterns_rejected(*, pytester: pytest.Pytester) -> None:
    """An empty pattern list is rejected before nested collection."""
    root = _suite(pytester=pytester)
    with pytest.raises(
        expected_exception=PatternValidationError, match="no patterns"
    ):
        check_partition(patterns=(), rootdir=root)


def test_whitespace_patterns_rejected(*, pytester: pytest.Pytester) -> None:
    """Whitespace-only patterns are rejected as empty."""
    root = _suite(pytester=pytester)
    with pytest.raises(
        expected_exception=PatternValidationError, match="non-empty"
    ):
        check_partition(patterns=("  ", "\t"), rootdir=root)


def test_empty_string_pattern_rejected(*, pytester: pytest.Pytester) -> None:
    """An empty-string pattern is a validation error, not a nested failure."""
    root = _suite(pytester=pytester)
    with pytest.raises(
        expected_exception=PatternValidationError, match="non-empty"
    ):
        check_partition(patterns=("", "test_alpha.py"), rootdir=root)


def test_duplicate_patterns_rejected(*, pytester: pytest.Pytester) -> None:
    """Duplicate patterns are rejected by the shared API."""
    root = _suite(pytester=pytester)
    with pytest.raises(
        expected_exception=PatternValidationError, match="duplicate"
    ):
        check_partition(
            patterns=("test_alpha.py", "test_alpha.py"),
            rootdir=root,
        )


def test_collect_node_ids_rootdir_defaults_to_cwd(
    *, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Omitting rootdir collects from the current working directory."""
    root = _suite(pytester=pytester)
    monkeypatch.chdir(path=root)
    assert collect_node_ids(pattern="test_alpha.py", rootdir=None) == {
        "test_alpha.py::test_one",
        "test_alpha.py::test_two",
    }


def test_collection_modifyitems_is_observed(
    *, pytester: pytest.Pytester
) -> None:
    """Final node IDs include pytest_collection_modifyitems removals."""
    root = _suite(pytester=pytester)
    _ = pytester.makeconftest(
        source="""
        def pytest_collection_modifyitems(config, items):
            del items[1:]
        """
    )
    assert collect_node_ids(pattern=".", rootdir=root) == {
        "test_alpha.py::test_one",
    }
