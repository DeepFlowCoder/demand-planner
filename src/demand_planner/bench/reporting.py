"""Present the same measured pesos in Markdown and an offline MLflow experiment."""

import json
import os
from pathlib import Path

SECTIONS = ("bench", "uncensored")  # the README table of the contenders that decide the winner, and decision 008's run


def table(record: dict, decide: bool = True) -> str:
    scope = "Full comparison window" if record["full_comparison_window"] else "Reduced validation run, not a ranking"
    rows = [
        f"{scope}: {record['cohort_series']:,} series across {record['cohort_stores']} stores; "
        f"{record['weekly_cutoffs']} weekly cut(s) and {record['replay_days']} replay day(s).",
        "",
        "| Contender | Lost margin (MXN) | Waste (MXN) | Holding (MXN) | Total (MXN) | 95% interval (MXN) |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    money = lambda value: f"{value:,.2f}"  # noqa: E731
    for name, costs in {**record["costs"], "perfect-demand": record["perfect_demand"]}.items():
        fields = [money(costs[k]) for k in ("lost_mxn", "waste_mxn", "holding_mxn", "total_mxn")]
        mark = "" if costs.get("rerun", True) else " (not rerun)"
        rows.append(f"| {name}{mark} | {' | '.join(fields)} | {' – '.join(map(money, costs['total_ci95']))} |")
    if record["pairs"]:
        rows.extend(
            [
                "",
                "Paired differences on the same store draws; a pair is separated when the interval excludes zero.",
                "",
                "| Cheaper | Than | Saving (MXN) | 95% paired interval (MXN) | Stores cheaper | Separated |",
                "| --- | --- | ---: | ---: | ---: | :---: |",
            ]
        )
        for p in record["pairs"]:
            interval = " – ".join(map(money, p["saving_ci95"]))
            rows.append(
                f"| {p['cheaper']} | {p['other']} | {money(p['saving_mxn'])} | {interval} | "
                f"{p['stores_cheaper']} of {p['stores']} | {'yes' if p['separated'] else 'no'} |"
            )
    if decide:
        rows.extend(
            ["", f"Decision: {record['decision']['winner'] or 'no winner'}. {record['decision']['reason']}", ""]
        )
    better = record["perfect_demand"]["lower_cost_contenders"]
    if better:
        rows.extend([f"Lower cost than the perfect-demand reference: {', '.join(better)}.", ""])
    rows.extend(f"- `{name}`: {status}" for name, status in record["contenders"].items() if isinstance(status, str))
    return "\n".join(rows).rstrip()


def render(leaderboard: Path, readme: Path | None, section: str = "bench") -> None:
    """Print the table, or replace the one between `section`'s markers in `readme`.

    A section other than the main leaderboard compares a chosen few contenders, so it shows no winner: the pairs
    carry its decision.
    """
    start, end = f"<!-- {section}:start -->", f"<!-- {section}:end -->"
    text = table(json.loads(leaderboard.read_text()), decide=section == "bench")
    if readme is None:
        print(text)
        return
    existing = readme.read_text()
    head, sep, tail = existing.partition(start)
    _, stop, ending = tail.partition(end)
    if not sep or not stop or start in ending or end in head:
        raise ValueError(f"{readme} needs one unique pair of {section} markers")
    readme.write_text(f"{head}{start}\n\n{text}\n\n{end}{ending}")


def track(leaderboard: Path, local_db: Path) -> None:
    os.environ["MLFLOW_DISABLE_TELEMETRY"] = "true"
    from mlflow import MlflowClient

    local_db.parent.mkdir(parents=True, exist_ok=True)
    client = MlflowClient(tracking_uri=f"sqlite:///{local_db.resolve()}")
    experiment = "fictitious-demand-benchmark"
    experiment_dir = (local_db.parent / "artifacts").resolve().as_uri()
    old = client.get_experiment_by_name(experiment)
    experiment_id = old.experiment_id if old else client.create_experiment(experiment, artifact_location=experiment_dir)
    record = json.loads(leaderboard.read_text())
    for name, costs in {**record["costs"], "perfect-demand": record["perfect_demand"]}.items():
        run = client.create_run(experiment_id, run_name=name)
        run_id = run.info.run_id
        for key in ("cohort_series", "first_cutoff", "last_cutoff"):
            client.log_param(run_id, key, record[key])
        for key in ("lost_mxn", "waste_mxn", "holding_mxn", "total_mxn"):
            client.log_metric(run_id, key, costs[key])
        client.log_artifact(run_id, str(leaderboard))
        client.set_terminated(run_id)
    print(f"Tracked {len(record['costs']) + 1} completed runs in {local_db.name}")
