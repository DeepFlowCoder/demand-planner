"""Agent memory. Intent (DEP-33): every agent session loads one short AGENTS.md through the CLAUDE.md pointer, and
what it loads names this project and points only at commands and files that exist."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# backpass, which maintains AGENTS.md, budgets the always-loaded memory at 5,000 tokens of 4 UTF-8 bytes each.
BUDGET_BYTES = 5_000 * 4
IMPORT = re.compile(r"^@(\S+)\s*$", re.M)
COMMENT = re.compile(r"<!--.*?-->", re.S)
CODE = re.compile(r"`([^`\n]+)`")
# A fallback the memory gives for when make is missing: "`<recipe>` (<target>)".
FALLBACK = re.compile(r"`([^`\n]+)` \(([a-z][\w-]*)\)")


def loaded(path: Path, depth: int = 0) -> str:
    """The text Claude Code loads from a memory file: each `@path` line becomes that file's text, read relative to the
    importing file, up to the five hops Claude Code follows."""
    if depth > 5:
        raise RecursionError(f"{path}: more than five import hops")
    text = path.read_text()
    return IMPORT.sub(lambda m: loaded((path.parent / m.group(1)).resolve(strict=True), depth + 1), text)


def memory() -> str:
    return (ROOT / "AGENTS.md").read_text()


def recipes() -> dict[str, list[str]]:
    """Each Makefile target with its recipe lines, $(UV) read as the default uv."""
    targets: dict[str, list[str]] = {}
    current = None
    for line in (ROOT / "Makefile").read_text().splitlines():
        if match := re.match(r"^([a-z][\w-]*):", line):
            current = targets.setdefault(match.group(1), [])
        elif line.startswith("\t") and current is not None:
            current.append(line.strip().replace("$(UV)", "uv"))
    return targets


def test_claude_md_is_only_a_pointer_that_loads_agents_md():
    pointer = (ROOT / "CLAUDE.md").read_text()
    assert IMPORT.findall(pointer) == ["AGENTS.md"]
    assert IMPORT.sub("", COMMENT.sub("", pointer)).strip() == ""
    assert loaded(ROOT / "CLAUDE.md").strip().endswith(memory().strip())


def test_a_pointer_to_a_missing_memory_file_fails(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("@AGENTS.md\n")
    with pytest.raises(FileNotFoundError):
        loaded(tmp_path / "CLAUDE.md")


def test_the_loaded_memory_names_this_project_before_anything_else():
    name = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["name"]
    lines = [line for line in COMMENT.sub("", loaded(ROOT / "CLAUDE.md")).splitlines() if line.strip()]
    assert lines[0].startswith("# ")
    assert lines[1].startswith(f"{name}: ")


def test_the_memory_fits_the_budget_every_session_pays():
    assert len((ROOT / "AGENTS.md").read_bytes()) <= BUDGET_BYTES


def test_every_make_target_the_memory_names_exists():
    named = set(re.findall(r"`make ([a-z][\w-]*)", memory()))
    assert named - set(recipes()) == set()


def test_each_fallback_for_a_missing_make_is_that_targets_recipe():
    fallbacks = FALLBACK.findall(memory())
    assert fallbacks, "the memory gives no fallback recipe"
    targets = recipes()
    assert [(command, target) for command, target in fallbacks if command not in targets.get(target, [])] == []


def test_every_repository_path_the_memory_names_exists():
    paths = [
        token
        for token in CODE.findall(memory())
        if "/" in token and " " not in token and "*" not in token and not token.startswith(("http", "~", "$", "-"))
    ]
    assert paths
    assert [path for path in paths if not (ROOT / path).exists()] == []
