"""model.reference: a statistics year drawn in front of the horizons (D27)."""

from types import SimpleNamespace

import pandas as pd
import plotly.graph_objects as go
import pytest

from pypsa2html import reference


def _ctx(tmp_path, rows, year=2025):
    path = tmp_path / "stats.csv"
    pd.DataFrame(rows, columns=["node", "table", "row", "year", "value", "unit", "source"]).to_csv(
        path, index=False
    )
    model = SimpleNamespace(reference=SimpleNamespace(year=year, file=str(path), label="statistics"))
    return SimpleNamespace(config=SimpleNamespace(model=model, root=tmp_path), _files={})


ROWS = [
    ("DE", "capacity.power", "CCGT", 2025, 1000.0, "MW", "src A"),
    ("DE", "capacity.power", "coal", 2025, 500.0, "MW", "src A | src B"),
    ("DE", "indicator.ghg_sector", "tra_ghg", 2025, 140.0, "MtCO2/year", "src C"),
    ("DE", "capacity.power", "CCGT", 2024, 999.0, "MW", "other year"),
]


def test_off_without_year_or_file(tmp_path):
    ctx = _ctx(tmp_path, ROWS, year=None)
    table = pd.DataFrame({"2030": [1.0]}, index=["CCGT"])
    assert reference.prepend_columns(ctx, "DE", "capacity.power", table) is table
    assert reference.take_used(ctx) == set()


def test_prepend_columns_adds_rows_and_first_column(tmp_path):
    ctx = _ctx(tmp_path, ROWS)
    table = pd.DataFrame({"2030": [2.0, 3.0], "2040": [4.0, 5.0]}, index=["CCGT", "solar"])
    out = reference.prepend_columns(ctx, "DE", "capacity.power", table)
    assert list(out.columns) == ["2025", "2030", "2040"]
    assert out.loc["CCGT", "2025"] == 1000.0  # the 2024 row of the file is ignored
    assert out.loc["coal"].tolist() == [500.0, 0.0, 0.0]  # row only in the statistics
    assert out.loc["solar", "2025"] == 0.0
    # idempotent
    again = reference.prepend_columns(ctx, "DE", "capacity.power", out)
    assert list(again.columns) == ["2025", "2030", "2040"]
    assert reference.take_used(ctx) == {"capacity.power"}
    assert reference.take_used(ctx) == set()


def test_zero_reference_row_absent_from_the_scenario_is_not_added(tmp_path):
    rows = ROWS + [("DE", "capacity.power", "solar PV (tracking)", 2025, 0.0, "MW", "src A")]
    ctx = _ctx(tmp_path, rows)
    table = pd.DataFrame({"2030": [2.0]}, index=["CCGT"])
    out = reference.prepend_columns(ctx, "DE", "capacity.power", table)
    assert "solar PV (tracking)" not in out.index
    assert "coal" in out.index


def test_table_or_node_absent_leaves_the_table(tmp_path):
    ctx = _ctx(tmp_path, ROWS)
    table = pd.DataFrame({"2030": [1.0]}, index=["x"])
    assert reference.prepend_columns(ctx, "FR", "capacity.power", table) is table
    assert reference.prepend_columns(ctx, "DE", "cost.total", table) is table


def test_prepend_row_on_indicator_frame(tmp_path):
    ctx = _ctx(tmp_path, ROWS)
    frame = pd.DataFrame({"tra_ghg": [100.0], "ind_ghg": [50.0]}, index=pd.Index([2030], name="Year"))
    out = reference.prepend_row(ctx, "DE", "indicator.ghg_sector", frame)
    assert list(out.index) == [2025, 2030]
    assert out.loc[2025, "tra_ghg"] == 140.0 and out.loc[2025, "ind_ghg"] == 0.0
    assert out.index.name == "Year"


def test_note_lists_distinct_sources(tmp_path):
    ctx = _ctx(tmp_path, ROWS)
    note = reference.note_html(ctx, "DE", {"capacity.power"})
    assert "2025: statistics" in note
    assert note.count("src A") == 1 and "src B" in note and "src C" not in note


def test_mark_figure_pins_category_order(tmp_path):
    ctx = _ctx(tmp_path, ROWS)
    fig = go.Figure([go.Bar(x=["2030", "2040"], y=[1, 2]), go.Bar(x=["2025"], y=[3])])
    reference.mark_figure(ctx, fig)
    assert list(fig.layout.xaxis.categoryarray) == ["2025", "2030", "2040"]
    assert len(fig.layout.shapes) == 1 and fig.layout.shapes[0].x0 == -0.5


def test_mark_figure_numeric_axis(tmp_path):
    ctx = _ctx(tmp_path, ROWS)
    fig = go.Figure([go.Scatter(x=[2025, 2030, 2040], y=[1, 2, 3])])
    reference.mark_figure(ctx, fig)
    assert fig.layout.shapes[0].x0 == pytest.approx(2025)
    assert fig.layout.shapes[0].x1 == pytest.approx(2027.5)


def test_fec_views_cut_from_the_matrix(tmp_path):
    from pypsa2html.charts import indicators as ind

    rows = [
        ("DE", "indicator.fec_matrix", "elc_fe>res", 2025, 10.0, "TWh/year", "s"),
        ("DE", "indicator.fec_matrix", "elc_fe>ind", 2025, 20.0, "TWh/year", "s"),
        ("DE", "indicator.fec_matrix", "gaz_fe>res", 2025, 5.0, "TWh/year", "s"),
    ]
    ctx = _ctx(tmp_path, rows)
    matrix = ind._fec_matrix(ctx, "DE")
    by_sector = pd.DataFrame({"res": [1.0], "ind": [1.0]}, index=[2030])
    out = ind._ref_row(ctx, by_sector, matrix, axis=0)
    assert out.loc[2025, "res"] == 15.0 and out.loc[2025, "ind"] == 20.0
    elc = ind._ref_row(ctx, by_sector, matrix, axis=0, only="elc_fe")
    assert elc.loc[2025, "res"] == 10.0
    by_carrier = pd.DataFrame({"elc_fe": [1.0]}, index=[2030])
    res = ind._ref_row(ctx, by_carrier, matrix, axis=1, only="res")
    assert res.loc[2025, "gaz_fe"] == 5.0 and res.loc[2025, "elc_fe"] == 10.0
    # a carrier without statistics keeps its frame unchanged
    assert ind._ref_row(ctx, by_sector, matrix, axis=0, only="hyd_fe") is by_sector
