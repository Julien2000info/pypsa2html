"""Faceted capacity charts mirror the legacy panel layout."""

from __future__ import annotations

import pandas as pd

from pypsa2html.charts.results import (
    _POWER_GROUPS,
    _POWER_GROUPS_AGGREGATE,
    _SOLAR_PV,
    _STORAGE_GROUPS,
    _faceted_capacity_chart,
    _fold_groups,
)


def test_faceted_power_capacity_fills_missing_techs_with_zeros():
    years = ["2025", "2030", "2040", "2050"]
    table = pd.DataFrame(
        {
            "2025": [1e3, 2e3, 0.0, 5e3],
            "2030": [2e3, 3e3, 1e3, 6e3],
            "2040": [3e3, 4e3, 2e3, 7e3],
            "2050": [4e3, 5e3, 3e3, 8e3],
        },
        index=["solar PV (rooftop)", "onshore wind", "offshore wind", "CCGT"],
    )
    fig = _faceted_capacity_chart(table, _POWER_GROUPS, unit="GW")
    assert fig is not None
    names = {t.name for t in fig.data}
    assert "Solar PV (rooftop)" in names and "Nuclear" in names and "CCGT" in names
    solar = next(t for t in fig.data if t.name == "Solar PV (rooftop)")
    assert list(solar.y) == [1.0, 2.0, 3.0, 4.0]
    assert list(solar.x) == years
    nuclear = next(t for t in fig.data if t.name == "Nuclear")
    assert list(nuclear.y) == [0.0, 0.0, 0.0, 0.0]


def test_pv_panel_carries_the_three_carriers_separately():
    """Ground / rooftop / tracking PV are three bars, not one.

    In the Walloon runs the split moves while the total barely does — ground
    PV goes to zero by 2050 and tracking PV appears — which a single "solar"
    bar hides.  See ``_SOLAR_PV`` in ``charts/results.py``.
    """
    table = pd.DataFrame(
        {"2025": [1770.0, 2318.0, 0.0], "2050": [5250.0, 0.0, 1305.0]},
        index=_SOLAR_PV,
    )
    fig = _faceted_capacity_chart(table, [_SOLAR_PV], unit="GW")
    assert fig is not None
    # largest first in the earliest horizon (user, 2026-11-10)
    assert [t.name for t in fig.data] == [
        "Solar PV (ground)",
        "Solar PV (rooftop)",
        "Solar PV (tracking)",
    ]
    assert list(fig.data[0].y) == [2.318, 0.0]
    assert list(fig.data[2].y) == [0.0, 1.305]
    # The panel heading stays short: the members are named in the legend.
    assert fig.layout.annotations[0].text == "Solar PV"


def test_capacity_factor_panels_fold_pv_back_to_one_bar():
    """Three capacities, one capacity factor — see ``UTILISATION_FOLD``."""
    assert _fold_groups(_POWER_GROUPS)[0] == ["solar"]
    assert _fold_groups(_POWER_GROUPS_AGGREGATE)[0] == ["solar"]
    # Everything else is untouched.
    assert _fold_groups(_POWER_GROUPS)[1:] == _POWER_GROUPS[1:]


def test_faceted_storage_capacity_panels():
    table = pd.DataFrame(
        {"2030": [4e3, 1e5, 8e6], "2040": [5e3, 2e5, 8e6]},
        index=["Grid-scale battery", "Thermal Energy Storage", "Gas storage"],
    )
    fig = _faceted_capacity_chart(
        table, _STORAGE_GROUPS, unit="GWh", shared_y=False, height=500
    )
    assert fig is not None
    assert {t.name for t in fig.data} == {
        "Grid-scale battery",
        "Thermal Energy Storage",
        "Gas storage",
        "Methanol storage",  # its panel is dropped upstream when absent
    }


def test_faceted_capacity_returns_none_for_empty_table():
    assert _faceted_capacity_chart(pd.DataFrame(), _POWER_GROUPS, unit="GW") is None


def test_pv_panel_stacks_while_every_other_panel_stays_grouped():
    """The three PV carriers add up to one fleet, so the capacity panel stacks.

    Plotly's ``barmode`` is figure-wide, so the per-panel choice rides on
    ``offsetgroup``: the PV traces share one, the rest each get their own.
    """
    from pypsa2html.charts.results import _STACKED_CAPACITY_PANELS

    table = pd.DataFrame(
        {"2025": [1770.0, 2318.0, 0.0, 3000.0, 500.0], "2050": [5250.0, 0.0, 1305.0, 4000.0, 900.0]},
        index=[*_SOLAR_PV, "onshore wind", "offshore wind"],
    )
    fig = _faceted_capacity_chart(
        table, _POWER_GROUPS, unit="GW", stacked_groups=_STACKED_CAPACITY_PANELS
    )
    assert fig.layout.barmode == "relative"
    by_name = {t.name: t for t in fig.data}
    pv = [by_name[n] for n in ("Solar PV (rooftop)", "Solar PV (ground)", "Solar PV (tracking)")]
    assert len({t.offsetgroup for t in pv}) == 1, "PV must share one slot to stack"
    wind = [by_name["Onshore wind"], by_name["Offshore wind"]]
    assert len({t.offsetgroup for t in wind}) == 2, "wind must keep separate slots"
    # The stack is the sum, and the values themselves are untouched.
    assert [sum(v) for v in zip(*(t.y for t in pv))] == [4.088, 6.555]


def test_capacity_factor_panels_are_never_stacked():
    """Capacity factors are intensive: stacking three would invent a number."""
    table = pd.DataFrame(
        {"2025": [0.11, 0.25, 0.4], "2050": [0.13, 0.26, 0.45]},
        index=["solar", "onshore wind", "offshore wind"],
    )
    fig = _faceted_capacity_chart(
        _fold_groups(_POWER_GROUPS) and table,
        _fold_groups(_POWER_GROUPS),
        unit="%",
        scale=100.0,
        shared_y=False,
        fill_missing=False,
    )
    assert fig.layout.barmode == "group"
    assert len({t.offsetgroup for t in fig.data}) == len(fig.data)


def test_power_to_heat_panel_splits_heat_pumps_from_resistive_heaters_and_stacks_them():
    """One ``power-to-heat`` bar became two rows; the panel stacks, so the total survives.

    Heat pumps (about 3 MW_th of heat per MW_e) and resistive heaters (one) say
    different things about the heating system, and a single bar said neither.
    """
    from pypsa2html.charts.results import _POWER_TO_HEAT, _STACKED_CAPACITY_PANELS, _panel_title

    assert _POWER_TO_HEAT == ["heat pump", "resistive heater"]
    assert _panel_title(_POWER_TO_HEAT) in _STACKED_CAPACITY_PANELS
    table = pd.DataFrame(
        {"2030": [1200.0, 800.0], "2050": [4000.0, 1500.0]},
        index=["heat pump", "resistive heater"],
    )
    fig = _faceted_capacity_chart(
        table, _POWER_GROUPS, unit="GW", stacked_groups=_STACKED_CAPACITY_PANELS
    )
    by_name = {t.name: t for t in fig.data}
    parts = [by_name["Heat pump"], by_name["Resistive heater"]]
    assert len({t.offsetgroup for t in parts}) == 1, "the two must share a slot to stack"
    assert [sum(v) for v in zip(*(t.y for t in parts))] == [2.0, 5.5]
    assert "Power-to-heat (thermal)" in [a.text for a in fig.layout.annotations]


def test_capacity_view_keeps_heat_pumps_and_resistive_heaters_apart():
    from pypsa2html.charts.base import apply_tech_map

    carriers = pd.Series([
        "urban central air heat pump", "rural ground heat pump",
        "urban central resistive heater", "residential rural resistive heater",
    ])
    mapped = apply_tech_map(carriers, "capacities").tolist()
    assert mapped == ["heat pump", "heat pump", "resistive heater", "resistive heater"]
    # The cost and map views still use the combined group.
    assert set(apply_tech_map(carriers, "costs")) == {"power-to-heat"}


def test_power_to_heat_key_figure_still_sums_both_rows():
    from pypsa2html.metrics import load_kpis

    kpi = next(k for k in load_kpis() if k.id == "cap_power_to_heat")
    assert sorted(kpi.rows) == ["heat pump", "resistive heater"]


def test_key_figure_panels_take_their_own_unit_and_keep_gaps():
    """A GWh panel next to GW panels; a horizon without a value stays empty."""
    import numpy as np
    import pandas as pd

    from pypsa2html.charts.keyfigures import _capacity_panels

    _KF_BATTERY_PANEL = "Batteries: energy capacity (GWh)"
    _KF_PANEL_UNITS = {_KF_BATTERY_PANEL: "GWh"}

    table = pd.DataFrame(
        {"2025": [1000.0, np.nan], "2030": [2000.0, 5000.0]},
        index=["onshore wind", "Grid-scale battery"],
    )
    panels = (("Wind", ("onshore wind",)), (_KF_BATTERY_PANEL, ("Grid-scale battery",)))
    fig = _capacity_panels(table, panels, unit="GW", units=_KF_PANEL_UNITS)
    battery = next(t for t in fig.data if t.name == "Grid-scale battery")
    assert "GWh" in battery.hovertemplate
    assert np.isnan(battery.y[0]) and battery.y[1] == 5.0
    assert fig.layout.yaxis2.title.text == "GWh"
    assert fig.layout.yaxis.title.text == "GW"


def test_installed_capacities_leave_battery_energy_to_the_storage_chart():
    """Battery energy (GWh) is in the storage chart only (user, 2026-12-03)."""
    from pypsa2html.charts.keyfigures import _KF_POWER_PANELS, _KF_STORAGE_PANELS

    techs = {t for _title, group in _KF_POWER_PANELS for t in group}
    assert "Grid-scale battery" not in techs
    assert "battery power" in techs
    assert "Grid-scale battery" in _KF_STORAGE_PANELS


def test_trend_lines_needed_rate_and_recent_pace():
    """Solar PV / Wind panels: straight line 2025 -> 2040 at the average rate needed to
    reach the modelled 2040 capacity, and the statistics' pace (user, 2026-12-07)."""
    import numpy as np

    from pypsa2html.charts.keyfigures import _capacity_panels, trend_lines

    table = pd.DataFrame(
        {"2025": [8000.0, 2000.0, 5000.0, 4000.0], "2030": [15000.0, 5000.0, 7000.0, 1.0],
         "2035": [20000.0, 6000.0, 9000.0, 1.0], "2040": [25000.0, 7000.0, 12000.0, 0.0]},
        index=["solar PV (ground)", "solar PV (rooftop)", "onshore wind", "nuclear"],
    )
    panels = (("Solar PV", ("solar PV (ground)", "solar PV (rooftop)")),
              ("Wind", ("onshore wind", "offshore wind")),
              ("Nuclear (electric output)", ("nuclear",)))
    lines = trend_lines(table, panels, 2025, pd.Series({"Solar PV": 1000.0}))
    assert set(lines) == {"Solar PV", "Wind"}  # nuclear: no line
    solar = {k: (v, r) for k, v, r in lines["Solar PV"]}
    needed, n = solar["needed"]
    assert np.isclose(n, 22000.0 / 15)
    assert np.isclose(needed["2040"], 32000.0) and needed["2025"] == 10000.0
    pace, s = solar["pace"]
    assert s == 1000.0 and pace["2040"] == 25000.0
    assert [k for k, _v, _r in lines["Wind"]] == ["needed"]  # no slope for wind

    fig = _capacity_panels(table, panels, unit="GW", lines=lines, ref_year=2025)
    scatters = [t for t in fig.data if t.type == "scatter"]
    assert len(scatters) == 3
    assert sum(bool(t.showlegend) for t in scatters) == 2  # one legend entry per kind
    assert list(scatters[0].x) == ["2025", "2030", "2035", "2040"]  # category axis kept
    assert fig.layout.xaxis.type != "linear"
    notes = {a.text: a for a in fig.layout.annotations if "GW/yr" in (a.text or "")}
    above = notes["+1.5 GW/yr"]  # needed: above the middle of its line
    assert above.xref == "x domain" and above.x == 0.5 and np.isclose(above.y, 21.0)
    assert above.yanchor == "bottom" and above.font.size == 10
    below = notes["+1.0 GW/yr"]  # pace: below the middle of its line
    assert below.x == 0.5 and np.isclose(below.y, 17.5) and below.yanchor == "top"
    wind = [a for a in fig.layout.annotations if a.xref == "x2 domain"]
    assert len(wind) == 1  # wind panel: its own axis


def test_pace_line_names_the_years_of_the_statistics():
    """Legend of the pace line: years read from the source text (user, 2026-12-15)."""
    from pypsa2html.charts.keyfigures import _capacity_panels, _pace_years, trend_lines

    years = _pace_years(["Ember, installed capacity, least-squares slope over 2023-2025, x"])
    assert years == "2023\u20132025"
    assert _pace_years(["Ember"]) is None
    table = pd.DataFrame({"2025": [1000.0], "2040": [2000.0]}, index=["onshore wind"])
    panels = (("Wind", ("onshore wind",)),)
    lines = trend_lines(table, panels, 2025, pd.Series({"Wind": 50.0}))
    fig = _capacity_panels(table, panels, unit="GW", lines=lines, ref_year=2025,
                           pace_years=years)
    assert "Recent deployment pace (2023\u20132025 average), continued from 2025" in [
        t.name for t in fig.data]


def test_trend_lines_need_the_reference_year():
    from pypsa2html.charts.keyfigures import trend_lines

    table = pd.DataFrame({"2030": [1.0], "2040": [2.0]}, index=["onshore wind"])
    assert trend_lines(table, (("Wind", ("onshore wind",)),), 2025, None) == {}
    table = pd.DataFrame({"2025": [1000.0], "2030": [2000.0]}, index=["onshore wind"])
    lines = trend_lines(table, (("Wind", ("onshore wind",)),), 2025,
                        pd.Series({"Wind": 500.0}))
    assert [k for k, _v, _r in lines["Wind"]] == ["pace"]  # no 2040: no needed line
