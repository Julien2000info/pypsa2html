"""Direct electrification rate per sector (user, 2026-12-10)."""

from types import SimpleNamespace

import pandas as pd
import pytest

from pypsa2html.charts import indicators as charts


def test_rate_per_sector_without_ambient_heat(monkeypatch):
    years = pd.Index([2030, 2040])
    data = SimpleNamespace(fec_by_carrier={
        # buildings: 40 electricity, 20 ambient heat (left out), 60 gas
        "res": pd.DataFrame({"elc_fe": [40.0, 80.0], "pac_fe": [20.0, 40.0],
                             "gaz_fe": [60.0, 20.0]}, index=years),
        # road: EV charging counts as electricity
        "tra": pd.DataFrame({"bev_fe": [10.0, 50.0], "pet_fe": [90.0, 50.0]}, index=years),
        # industry: ammonia is a feedstock (left out)
        "ind": pd.DataFrame({"elc_fe": [50.0, 60.0], "gaz_fe": [50.0, 40.0],
                             "amm_fe": [30.0, 30.0]}, index=years),
        "wati": pd.DataFrame({"pet_fe": [300.0, 300.0]}, index=years),  # left out
        "neind": pd.DataFrame({"pet_fe": [500.0, 500.0]}, index=years),  # left out
    })
    captured = {}
    monkeypatch.setattr(charts, "_data", lambda ctx, node, section: data)
    monkeypatch.setattr(charts, "_fec_matrix", lambda ctx, node: None)
    monkeypatch.setattr(charts, "_single",
                        lambda ctx, node, section, frame, builder: captured.setdefault(
                            "frame", frame))
    charts.electrification_rate(None, "EU", SimpleNamespace(title="t", unit="%"))
    f = captured["frame"]
    assert f.at[2030, "Buildings (residential and tertiary)"] == pytest.approx(40.0)
    assert f.at[2040, "Transport (road and rail)"] == pytest.approx(50.0)
    assert f.at[2030, "All sectors, incl. international aviation"] == pytest.approx(100 * 100 / 300, abs=0.01)
    assert f.at[2040, "Industry (energy uses)"] == pytest.approx(60.0)
    assert "Agriculture" not in f.columns  # no data, no line
