"""Checks the links of every Markdown file: relative ones against the files, and with `--external` over HTTP."""

from __future__ import annotations

import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)|<(https?://[^>\s]+)>")
FENCE = re.compile(r"```.*?```", re.S)
USER_AGENT = "demand-planner-link-check"
# The manager page exists only once the pages workflow has deployed it, which happens after this check passes on the
# change that adds the link; that workflow builds and publishes it, so it is not fetched here.
OWN_PAGE = "https://deepflowcoder.github.io/demand-planner/"


def markdown_files() -> list[Path]:
    names = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    return [ROOT / name for name in names if "node_modules" not in name]


def links(path: Path) -> list[str]:
    text = FENCE.sub("", path.read_text())
    return [a or b for a, b in LINK.findall(text)]


def broken_relative(path: Path, target: str) -> bool:
    file = target.split("#", 1)[0]
    return bool(file) and not (path.parent / file).resolve().exists()


def broken_external(url: str) -> str | None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=30):
            return None
    except urllib.error.HTTPError as error:
        return f"HTTP {error.code}"
    except (urllib.error.URLError, TimeoutError) as error:
        return str(error)


def main(argv: list[str]) -> int:
    problems = []
    external: dict[str, Path] = {}
    for path in markdown_files():
        for target in links(path):
            if target.startswith(("http://", "https://")):
                external.setdefault(target.split("#", 1)[0], path)
            elif not target.startswith(("mailto:", "#")) and broken_relative(path, target):
                problems.append(f"{path.relative_to(ROOT)}: no existe {target}")
    if "--external" in argv:
        for url, path in external.items():
            if url == OWN_PAGE:
                continue
            if (why := broken_external(url)) is not None:
                problems.append(f"{path.relative_to(ROOT)}: {url} ({why})")
    print("\n".join(problems), file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
