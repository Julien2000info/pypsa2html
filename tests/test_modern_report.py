"""The modern report: region detection, page, tables and spreadsheet from a data file."""

from __future__ import annotations

import json
import zipfile
from types import SimpleNamespace

import pandas as pd

from pypsa2html.modern import collect, render


def _network(countries):
    rows = {f"{c}0 {i}": {"country": c, "location": f"{c}0 {i}", "carrier": "AC"}
            for c in countries for i in range(2)}
    rows["EU gas"] = {"country": "", "location": "EU", "carrier": "gas"}
    return SimpleNamespace(buses=pd.DataFrame.from_dict(rows, orient="index"))


def test_country_groups_and_eu():
    eu = [c for c in collect.EU27 if c not in collect.EU_OPTIONAL]
    out = collect.node_overrides(_network(eu + ["NO"]), SimpleNamespace(groups=[]))["groups"]
    codes = [g["code"] for g in out]
    assert "EU" in codes and "NO" in codes and "BE" in codes
    members = next(g for g in out if g["code"] == "EU")["members"]
    assert "BE0 0" in members and not any(m.startswith("NO") for m in members)
    assert next(g for g in out if g["code"] == "BE")["members"] == ["BE0 0", "BE0 1"]


def test_no_eu_page_without_every_member():
    out = collect.node_overrides(_network(["BE", "FR", "DE"]), SimpleNamespace(groups=[]))["groups"]
    assert "EU" not in [g["code"] for g in out]


def test_series_aligns_on_years_and_drops_nan():
    s = collect.series("PV", "#f00", pd.Series({2030: 1.0, 2040: float("nan")}), [2025, 2030, 2040])
    assert s["values"] == [None, 1.0, None]


def _payload():
    years = [2025, 2030]
    charts = {
        "el_supply": collect.chart("el_supply", "Electricity supply", "TWh", "mix", years,
                                   [collect.series("Wind", "#00f", {2025: 1, 2030: 3}, years)], stats=2025),
        "fe_cube": collect.chart("fe_cube", "Final energy demand", "TWh", "cube", years, [], stats=2025,
                                 sectors=[{"code": "res", "name": "Buildings", "color": "#f00"}],
                                 carriers=[{"code": "elc_fe", "name": "Electricity", "color": "#00f", "ambient": False}],
                                 cube=[[[2.0]], [[3.0]]]),
        "cap_power": collect.chart("cap_power", "Installed power capacity", "GW", "panels", [], [], panels=[
            {"id": "nuclear", "title": "Nuclear", "unit": "GW", "flag": "fixed input, not optimised",
             "years": [2030], "series": [collect.series("Nuclear", "#f80", {2030: 2.0}, [2030])], "stats": None}]),
    }
    charts["kpis"] = collect.kpis(charts, [2030])
    return {"schema": 1, "region": {"code": "BE", "label": "Belgium", "kind": "country"}, "charts": charts}


def test_render_writes_page_tables_and_spreadsheet(tmp_path):
    (tmp_path / "data").mkdir()
    meta = {"regions": [{"code": "BE", "label": "Belgium", "kind": "country"}], "horizons": [2030],
            "stats_year": 2025, "stats_label": "statistics", "run": "r", "made": "now"}
    (tmp_path / "data" / "meta.json").write_text(json.dumps(meta))
    (tmp_path / "data" / "BE.json").write_text(json.dumps(collect.jsonable(_payload())))
    render.render(tmp_path)
    page = (tmp_path / "BE.html").read_text()
    assert 'id="report-data"' in page and 'href="#capacities"' in page and 'href="#heat"' not in page
    assert "BE.html" in (tmp_path / "index.html").read_text()
    with zipfile.ZipFile(tmp_path / "BE_tables.ods") as z:
        assert z.namelist()[0] == "mimetype"
        content = z.read("content.xml").decode()
    assert "Buildings | Electricity" in content and "Nuclear (fixed input, not optimised)" in content
    tables = dict((t, rows) for t, _c, rows in render.tables(json.loads((tmp_path / "data" / "BE.json").read_text())))
    assert tables["Electricity supply"][-1] == ("Total", "TWh", [1, 3])
    assert tables["Key figures"][0][0] == "Final energy consumption (energy use)"
