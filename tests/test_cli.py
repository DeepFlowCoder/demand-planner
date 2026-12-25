"""The local order command and the read-only MCP server (plan: any store's CSV files, nothing leaves the machine)."""

import asyncio
import json
import shutil
import socket
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from demand_planner import cli, mcp_server, ordering
from demand_planner.ordering import InputError, suggest

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
RESULTS = Path(__file__).resolve().parents[1] / "results"
SALES, STOCK = EXAMPLES / "ventas.csv", EXAMPLES / "inventario.csv"


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the order command opened a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_order_prints_the_suggestion_and_writes_the_reasons(tmp_path, capsys, no_network):
    out = tmp_path / "pedido.csv"
    assert cli.main(["order", str(SALES), str(STOCK), "--salida", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "Pedido sugerido al cierre del lunes 2026-11-30 (60 días de ventas" in printed
    saved = pd.read_csv(out)
    cola = saved[saved["producto"] == "Cola 600 ml"].iloc[0]
    # 60 days of the example store, forecast by AutoETS: 20 on the shelf and 14 short, so three cases of 6.
    assert (cola["pedir_unidades"], cola["pedir_cajas"], cola["existencia"]) == (18, 3, 20)
    assert "faltan 14" in cola["motivo"]


def test_formula_cells_in_the_exported_csv_are_plain_text(tmp_path):
    """Intent (DEP-20): a product named =HYPERLINK("x") must not run as a formula in a spreadsheet."""
    names = ['=HYPERLINK("x")', "+1", "-2", "@SUM(A1)", "\t=1", "\r=1", "Cola 600 ml"]
    frame = pd.DataFrame({"producto": names, "pedir_unidades": [-5, 1, 2, 3, 4, 5, 6]})
    out = tmp_path / "x.csv"
    cli.neutralize(frame).to_csv(out, index=False)
    saved = pd.read_csv(out, dtype=str, keep_default_na=False)
    assert list(saved["producto"]) == ['\'=HYPERLINK("x")', "'+1", "'-2", "'@SUM(A1)", "'\t=1", "'\r=1", "Cola 600 ml"]
    assert saved["pedir_unidades"][0] == "-5"  # a number is not text


def test_days_before_a_products_first_sale_are_unknown_not_zero(tmp_path, monkeypatch):
    """AutoETS fits the whole window, so days before a product's first sale must reach it as NaN, not zero."""
    seen = {}
    real = ordering.store_forecast

    def spy(values, last, source):
        seen["values"] = values
        return real(values, last, source)

    monkeypatch.setattr(ordering, "store_forecast", spy)
    sales = pd.read_csv(SALES)
    started = "2026-10-20"
    sales = sales[(sales["producto"] != "Cola 600 ml") | (sales["fecha"] >= started)]
    late = tmp_path / "ventas.csv"
    sales.to_csv(late, index=False)
    result = suggest(late, STOCK)
    row = seen["values"][list(result.lines["product"]).index("Cola 600 ml")]
    days = pd.date_range(end=pd.Timestamp(result.as_of), periods=len(row))
    assert np.isnan(row[days < pd.Timestamp(started)]).all() and np.isfinite(row[days >= pd.Timestamp(started)]).all()


def test_a_date_before_the_last_sale_orders_as_of_that_day():
    result = suggest(SALES, STOCK, pd.Timestamp("2026-11-23").date())
    assert result.as_of.isoformat() == "2026-11-23" and result.history_days == 53


def test_bad_rows_are_named_by_file_row_and_column(tmp_path, capsys):
    sales = pd.read_csv(SALES, dtype=str)
    sales.loc[4, "ventas"] = "-3"
    bad = tmp_path / "ventas.csv"
    sales.to_csv(bad, index=False)
    assert cli.main(["order", str(bad), str(STOCK)]) == 2
    assert "ventas: fila 6, columna ventas: '-3' no es un número no negativo" in capsys.readouterr().err


def test_too_little_history_is_refused(tmp_path):
    short = tmp_path / "ventas.csv"
    sales = pd.read_csv(SALES)
    sales[sales["fecha"] >= "2026-11-20"].to_csv(short, index=False)
    with pytest.raises(InputError, match="se necesitan al menos 28"):
        suggest(short, STOCK)


def test_english_headings_and_a_product_without_stock_row(tmp_path):
    sales = pd.read_csv(SALES).rename(columns={"fecha": "date", "producto": "product", "ventas": "sales"})
    sales.to_csv(tmp_path / "s.csv", index=False)
    stock = pd.read_csv(STOCK).rename(columns={"producto": "product", "existencia": "on_hand"})
    stock[stock["product"] != "Cola 600 ml"].to_csv(tmp_path / "i.csv", index=False)
    result = suggest(tmp_path / "s.csv", tmp_path / "i.csv")
    assert "Cola 600 ml" not in set(result.lines["product"])
    assert "sin renglón en inventario.csv" in result.omitted["Cola 600 ml"]


def call(server, name, arguments):
    """The tool's answer as a client sees it: the text of its first content block."""
    answer = asyncio.run(server.call_tool(name, arguments))
    blocks = answer[0] if isinstance(answer, tuple) else answer
    return blocks[0].text


def test_mcp_exposes_exactly_the_three_read_only_tools():
    server = mcp_server.build(EXAMPLES.resolve(), RESULTS)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert names == {"suggest_order", "explain_line", "backtest_summary"}


def test_mcp_suggests_and_explains_inside_the_allowed_folder():
    server = mcp_server.build(EXAMPLES.resolve(), RESULTS)
    order = json.loads(call(server, "suggest_order", {"ventas_csv": "ventas.csv", "inventario_csv": "inventario.csv"}))
    cola = next(line for line in order["lineas"] if line["producto"] == "Cola 600 ml")
    assert cola["pedir_unidades"] == 18 and order["al_cierre_de"] == "2026-11-30"
    text = call(
        server,
        "explain_line",
        {"ventas_csv": "ventas.csv", "inventario_csv": "inventario.csv", "producto": "Cola 600 ml"},
    )
    assert "pedir 18 piezas" in text


def test_mcp_refuses_files_outside_the_allowed_folder(tmp_path):
    shutil.copy(SALES, tmp_path / "ventas.csv")
    inside = tmp_path / "tienda"
    inside.mkdir()
    shutil.copy(STOCK, inside / "inventario.csv")
    server = mcp_server.build(inside.resolve(), RESULTS)
    with pytest.raises(Exception, match="fuera de la carpeta permitida"):
        call(server, "suggest_order", {"ventas_csv": "../ventas.csv", "inventario_csv": "inventario.csv"})


def test_backtest_summary_reads_the_committed_leaderboard():
    board = json.loads((RESULTS / "leaderboard.json").read_text())
    summary = mcp_server.backtest_summary(RESULTS)
    assert summary["tiendas_en_la_comparacion"] == board["cohort_stores"]
    assert summary["costo_total_mxn_por_modelo"]["chronos-2"]["total_mxn"] == round(
        board["costs"]["chronos-2"]["total_mxn"]
    )
    assert summary["oraculo_con_demanda_real_mxn"]["total_mxn"] == 485725


def test_readme_numbers_match_the_committed_results():
    from demand_planner import casestudy

    assert casestudy.main(["--check"]) == 0


def test_both_readmes_show_the_same_figures_in_every_block():
    # Intent: the English and the Spanish case study keep their figures in sync (the goal of the English README task).
    import re

    from demand_planner import casestudy

    def numbers(text: str) -> list[str]:
        return re.findall(r"\d[\d,.]*\d|\d", text)

    for name in casestudy.BLOCKS:
        english = casestudy.BLOCKS[name]("en")
        spanish = casestudy.BLOCKS[name]("es")
        assert numbers(english) == numbers(spanish), name


def test_each_readme_links_to_the_other_before_its_first_section():
    # Intent: each case study links to the other at the top (the goal of the English README task).
    from demand_planner import casestudy, links

    for lang, name in casestudy.FILES.items():
        other = next(file for other_lang, file in casestudy.FILES.items() if other_lang != lang)
        text = (casestudy.ROOT / name).read_text()
        assert links.links(casestudy.ROOT / name)[0] == other
        assert text.index(f"]({other})") < text.index("\n## ")


def test_readme_numbers_follow_the_results_not_the_text(monkeypatch):
    from demand_planner import casestudy

    board = json.loads((RESULTS / "leaderboard.json").read_text())
    board["costs"]["manager-last-week"]["total_mxn"] += 1000
    real = casestudy.load
    monkeypatch.setattr(casestudy, "load", lambda name: board if name == "leaderboard.json" else real(name))
    assert casestudy.main(["--check"]) == 1


def test_every_relative_link_in_the_markdown_files_exists():
    from demand_planner import links

    assert links.main([]) == 0


def test_a_missing_link_target_is_reported(tmp_path):
    from demand_planner import links

    page = tmp_path / "page.md"
    page.write_text("[ok](page.md#x) [gone](nada.md) ```\n[code](no.md)\n```")
    assert [t for t in links.links(page) if links.broken_relative(page, t)] == ["nada.md"]


def test_the_external_check_skips_only_the_pages_own_address(tmp_path, monkeypatch):
    from demand_planner import links

    page = tmp_path / "page.md"
    page.write_text(f"[page]({links.OWN_PAGE}) [other](https://example.org/x)")
    fetched = []
    monkeypatch.setattr(links, "markdown_files", lambda: [page])
    monkeypatch.setattr(links, "ROOT", tmp_path)
    monkeypatch.setattr(links, "broken_external", lambda url: fetched.append(url))
    assert links.main(["--external"]) == 0
    assert fetched == ["https://example.org/x"]
