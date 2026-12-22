"""Workflows. Intent (DEP-14): the page is rebuilt after each live run, because a push made with GITHUB_TOKEN does not
start pages.yml."""

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).parents[1] / ".github" / "workflows"


def load(name: str) -> dict:
    document = yaml.safe_load((WORKFLOWS / name).read_text())
    document["on"] = document.pop(True, document.get("on"))  # YAML reads the key `on` as a boolean
    return document


def test_pages_rebuilds_when_the_live_run_finishes_and_only_deploys_a_success():
    pages, live = load("pages.yml"), load("live.yml")
    trigger = pages["on"]["workflow_run"]
    assert trigger["workflows"] == [live["name"]] and trigger["types"] == ["completed"]
    assert "workflow_run.conclusion == 'success'" in pages["jobs"]["build"]["if"]
    assert pages["jobs"]["deploy"]["needs"] == "build"


def test_the_live_run_keeps_the_page_orders_it_writes():
    steps = " ".join(step.get("run", "") for step in load("live.yml")["jobs"]["advance"]["steps"])
    assert "results/live.json" in steps and "results/live_orders.json" in steps
