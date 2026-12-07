"""Pytest plugin for checking partitions after a test session."""

from __future__ import annotations

import shlex
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TypeGuard

import pytest

# Pytest 8.0 exposes the terminal hook's reporter type here.
# Pylint skips annotations on positional-only parameters.
# https://github.com/pylint-dev/pylint/issues/11939
from _pytest.terminal import TerminalReporter  # pylint: disable=import-private-name
from beartype import beartype

from pytest_partition_check import (
    NestedPytestError,
    PartitionError,
    PatternValidationError,
    check_partition,
)


@beartype
def pytest_addoption(parser: pytest.Parser, /) -> None:
    """Register command-line and configuration options."""
    group = parser.getgroup(name="partition-check")
    group.addoption(
        "--check-partition",
        action="append",
        default=None,
        metavar="PATTERN",
        help="Check that repeatable PATTERN values partition the test suite.",
    )
    group.addoption(
        "--partition-patterns-path",
        default=None,
        metavar="PATH",
        help="Read one partition pattern per line from PATH.",
    )
    parser.addini(
        name="partition_patterns_path",
        help="Path containing one partition pattern per line.",
        default="",
    )
    group.addoption(
        "--partition-disable-plugin",
        action="append",
        default=None,
        metavar="NAME",
        help="Disable NAME during nested partition collection.",
    )
    group.addoption(
        "--partition-extra-arg",
        action="append",
        default=None,
        metavar="ARG",
        help="Forward ARG to nested partition collection.",
    )
    parser.addini(
        name="partition_disable_plugins",
        help="Comma-separated plugins to disable during nested collection.",
        default="",
    )
    parser.addini(
        name="partition_extra_args",
        help="Whitespace-separated extra args for nested collection.",
        default="",
    )


def _is_iterable(value: object, /) -> TypeGuard[Iterable[object]]:
    """Recognize the values of a repeatable pytest option."""
    return isinstance(value, Iterable)


def _repeatable_option(*, config: pytest.Config, name: str) -> list[str]:
    """Read the ordered values of a repeatable option."""
    value: object = config.getoption(name=name)
    if _is_iterable(value):
        return [str(object=item) for item in value]
    return []


@beartype
def _patterns(*, config: pytest.Config) -> list[str]:
    """Return patterns configured on the command line or in a file."""
    direct = _repeatable_option(config=config, name="check_partition")
    cli_path_value: object = config.getoption(name="partition_patterns_path")
    ini_path_value: object = config.getini(name="partition_patterns_path")
    ini_path = str(object=ini_path_value)
    if cli_path_value is not None and cli_path_value != "":
        path_value = str(object=cli_path_value)
    else:
        path_value = ini_path
    if path_value == "":
        return direct
    path = Path(path_value)
    if not path.is_absolute():
        path = config.rootpath / path
    if not path.is_file():
        message = f"Patterns file not found: {path}"
        raise FileNotFoundError(message)
    file_patterns = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() != "" and not line.lstrip().startswith("#")
    ]
    return [*direct, *file_patterns]


@beartype
def _disable_plugins(*, config: pytest.Config) -> list[str]:
    """Return plugins to disable during nested collection."""
    cli_value = _repeatable_option(
        config=config, name="partition_disable_plugin"
    )
    ini_value: object = config.getini(name="partition_disable_plugins")
    ini_plugins = [
        part.strip()
        for part in str(object=ini_value).split(sep=",")
        if part.strip() != ""
    ]
    return [*cli_value, *ini_plugins]


@beartype
def _extra_args(*, config: pytest.Config) -> list[str]:
    """Return extra args for nested collection."""
    cli_value = _repeatable_option(config=config, name="partition_extra_arg")
    ini_option: object = config.getini(name="partition_extra_args")
    ini_value = str(object=ini_option)
    ini_args = shlex.split(s=ini_value) if ini_value != "" else []
    return [*cli_value, *ini_args]


@beartype
def pytest_sessionfinish(
    session: pytest.Session, exitstatus: int | pytest.ExitCode, /
) -> None:
    """Check the configured partition after the outer session finishes."""
    options: Mapping[str, object] = vars(session.config.option)
    if options.get("collectonly") is True:
        return
    if exitstatus not in {0, pytest.ExitCode.OK}:
        return
    try:
        patterns = _patterns(config=session.config)
    except FileNotFoundError as error:
        session.config.stash[_PARTITION_ERROR] = error
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        return
    if len(patterns) == 0:
        return
    try:
        check_partition(
            patterns=patterns,
            rootdir=session.config.rootpath,
            disable_plugins=_disable_plugins(config=session.config),
            extra_args=_extra_args(config=session.config),
        )
    except (
        NestedPytestError,
        PatternValidationError,
        PartitionError,
    ) as error:
        session.config.stash[_PARTITION_ERROR] = error
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


_PARTITION_ERROR = pytest.StashKey[BaseException]()


@beartype
def pytest_terminal_summary(
    terminalreporter: TerminalReporter, exitstatus: int, /
) -> None:
    """Show a partition failure in the terminal summary."""
    del exitstatus
    error = terminalreporter.config.stash.get(
        key=_PARTITION_ERROR, default=None
    )
    if error is not None:
        terminalreporter.write_sep(
            sep="=", title="partition check failed", red=True
        )
        terminalreporter.write_line(line=str(object=error), red=True)
