"""Phasing out imported fossil gas and oil: today's suppliers against the run's demand.

Three stacked-area charts (user, 2026-12-14): fossil gas, oil, and oil from the
security point of view (Norway / UK: their surplus only), for the supply region "EU" of the
import caps (:mod:`pypsa2html.extract.supply_limits`):

- **areas**: the region's supply in the statistics year (``model.reference``, table
  :data:`TABLE`, built by PATEX_PyPSA ``scripts/build_statistics_2025.py``), split by
  origin: net imports per supplier group (imports minus exports per group; Russia, United States, Middle East, North
  Africa, Caspian, other countries, Norway, United Kingdom) and domestic production.
  The import groups are **held at their statistics-year level** in every horizon, except
  Norway and the United Kingdom, scaled by their official production forecast
  (statistics rows ``<fuel>|trajectory <group>|<year>`` = production(year) /
  production(statistics year)), and domestic production: oil, **what the run
  produces** in the region (``<fuel> domestic`` of :meth:`SupplyBalance.self_sufficiency`,
  user 2026-12-14; the statistics year shows the statistic).
- **gas** (user, 2026-12-16): the merit order of :meth:`SupplyBalance.gas_origin` (EU,
  then Norway / UK, then the world), so this chart and the import tables agree:
  domestic = EU production used; Norway and the UK = their surplus after their own use.
- **black line**: the region's fossil demand: statistics year = production + imports -
  exports (all partners outside the region), horizons = the run's fossil supply of
  the region (``<fuel> domestic + imports - exports`` of
  :meth:`SupplyBalance.self_sufficiency`).

Where the line falls below the top of the stack, the suppliers above it are no longer
needed, the top one (Russia) first.
"""

from __future__ import annotations

import html

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from .. import reference
from ..report.render import figure_to_html
from .base import Html, _layout
from .supply_limits import _balances

#: statistics table of the chart (one node per region: "EU")
TABLE = "supply.phaseout"
#: region of the chart
REGION = "EU"
#: supplier groups, top of the stack first -> colour (fixed per group)
GROUPS = {
    "Russia": "#b2182b",
    "United States": "#2166ac",
    "Middle East": "#e08214",
    "North Africa": "#8c510a",
    "Caspian": "#35978f",
    "Other countries": "#a0a0a0",
    "Norway": "#5e3c99",
    "United Kingdom": "#de77ae",
    "Domestic production": "#4d9221",
}
#: groups of the gas chart only (oil: Caspian in "Other countries", user 2026-12-14)
GAS_ONLY = ("Caspian",)
#: groups that follow an official production forecast (statistics trajectory rows)
FORECAST = ("Norway", "United Kingdom")
DOMESTIC = "Domestic production"
#: fuel -> title words
FUELS = {"gas": "fossil gas", "oil": "oil (crude and products)"}


def _domestic(balance, fuel: str) -> float:
    """Fossil ``fuel`` produced in the region by the run [TWh/a]."""
    table = balance.self_sufficiency()
    key = f"{fuel} domestic"
    if REGION not in table.index or key not in table.columns:
        return float("nan")
    return float(table.at[REGION, key])


def _demand(balance, fuel: str) -> float:
    table = balance.self_sufficiency()
    if REGION not in table.index:
        return float("nan")
    row = table.loc[REGION]
    keys = [f"{fuel} {m}" for m in ("domestic", "imports", "exports")]
    if not all(k in row.index for k in keys):
        return float("nan")
    return float(row[keys[0]] + row[keys[1]] - row[keys[2]])


def _trajectory(values: pd.Series, fuel: str, group: str, year: int) -> float:
    """production(year) / production(statistics year) of a forecast group, linear
    between the years of the statistics rows; 1 without rows."""
    prefix = f"{fuel}|trajectory {group}|"
    rows = {int(k[len(prefix):]): float(v) for k, v in values.items()
            if str(k).startswith(prefix)}
    if not rows:
        return 1.0
    years = sorted(rows)
    return float(np.interp(year, years, [rows[y] for y in years]))


def _groups(fuel: str) -> list[str]:
    return [g for g in GROUPS if fuel == "gas" or g not in GAS_ONLY]


def _security(values: pd.Series, group: str, year: int) -> float:
    """Norway / UK surplus into the region in ``year`` (security view), linear between
    the years of the ``oil security|<group>|<year>`` rows, from the statistics year."""
    prefix = f"oil security|{group}|"
    rows = {int(k[len(prefix):]): float(v) for k, v in values.items()
            if str(k).startswith(prefix)}
    base = float(values.get(f"oil security|{group}", 0.0))
    if not rows:
        return base
    years = [SECURITY_BASE_YEAR, *sorted(rows)]
    return float(np.interp(year, years, [base, *(rows[y] for y in sorted(rows))]))


#: year of the surplus behind the ``oil security|<group>`` rows (2024 balances)
SECURITY_BASE_YEAR = 2025


def stack(ctx, fuel: str, security: bool = False) -> tuple[pd.DataFrame, pd.Series] | None:
    """(supply per group [TWh/a], years x groups; demand [TWh/a] per year), the
    statistics year first; ``None`` without statistics or import caps. ``security``
    (oil): Norway and the UK supply only their surplus x export share to the region
    (the market rule of the imports table), the other import groups the rest."""
    balances = _balances(ctx)
    values = reference.values(ctx, REGION, TABLE)
    ref_year = reference.year(ctx)
    if not balances or values is None or ref_year is None:
        return None
    groups = _groups(fuel)
    key = "oil security" if security else fuel
    base = {g: float(values.get(f"{key}|{g}", values.get(f"{fuel}|{g}", 0.0))
                     if g != DOMESTIC else values.get(f"{fuel}|{g}", 0.0)) for g in groups}
    if not any(base.values()) or (security and "oil security|Norway" not in values.index):
        return None
    rows = {ref_year: base}
    demand = {ref_year: float(values.get(f"{fuel}|demand", float("nan")))}
    for year, balance in balances.items():
        row = dict(base)
        for group in FORECAST:
            row[group] = (_security(values, group, year) if security
                          else base[group] * _trajectory(values, fuel, group, year))
        produced = _domestic(balance, fuel)
        if pd.notna(produced):
            row[DOMESTIC] = produced
        origin = balance.gas_origin() if fuel == "gas" else {}
        if origin:
            for group, code in (("Norway", "NO"), ("United Kingdom", "GB")):
                row[group] = origin.get(code, {}).get("surplus", 0.0)
        rows[year] = row
        demand[year] = _demand(balance, fuel)
    supply = pd.DataFrame(rows).T[groups]
    if security:  # groups that supply nothing (the UK: net importer) left out
        supply = supply.loc[:, supply.abs().max() > 1e-6]
    return supply, pd.Series(demand)


def _figure(ctx, fuel: str, security: bool = False) -> go.Figure | None:
    found = stack(ctx, fuel, security)
    if found is None:
        return None
    supply, demand = found
    years = list(supply.index)
    fig = go.Figure()
    for group in reversed(list(supply.columns)):  # bottom of the stack first
        fig.add_scatter(
            x=years, y=supply[group].round(1), name=group, mode="lines",
            stackgroup="supply", line={"width": 0.5, "color": GROUPS[group]},
            fillcolor=GROUPS[group],
            hovertemplate=f"{html.escape(group)}: %{{y:.0f}} TWh<extra></extra>",
        )
    fig.add_scatter(
        x=years, y=demand.round(1), name=f"EU demand of {FUELS[fuel]}",
        mode="lines+markers", line={"color": "#000000", "width": 3},
        marker={"size": 8, "color": "#000000"},
        hovertemplate="Demand: %{y:.0f} TWh<extra></extra>",
    )
    view = (": security view (Norway and UK: their surplus only)" if security else "")
    _layout(fig, title=f"EU {FUELS[fuel]}{view}: supply by origin (net imports per "
            f"group held at {years[0]}) and demand", unit="TWh/year", years=years)
    fig.update_layout(legend={"traceorder": "reversed"})
    reference._mark_used(ctx, TABLE)
    reference.mark_figure(ctx, fig)
    return fig


NOTE = (
    "Areas: supply of the EU region in {ref} (official statistics) by origin, as net "
    "imports per supplier group: imports from the group's countries minus the region's "
    "exports to them (e.g. gas and oil products sent to Ukraine or Switzerland are "
    "deducted from 'other countries'), so the groups add up to the region's net "
    "imports; stacked with Russia on top. Every import group is held at its {ref} level "
    "in all horizons except Norway, the United Kingdom and domestic production. Gas: the "
    "demand is met first by EU production, up to the national production forecasts "
    "restarted from 2025 statistics; then by Norway and the UK, up to their official "
    "production forecasts (Norwegian Offshore Directorate, NSTA October 2026) minus "
    "their own use and Switzerland's; the rest of the world comes last. Oil: Norway and the UK follow "
    "the same forecasts from their {ref} level, and domestic production is what the "
    "model produces in the EU. Gas: "
    "transit countries are "
    "booked to the origin of the gas: Tunisia to North Africa (Algerian gas), Turkey as "
    "reported by Bulgaria, Serbia and Belarus to Russia (TurkStream, Yamal), Turkey as "
    "reported by Greece and Albania to the Caspian (TANAP / TAP: Azerbaijani gas). "
    "Groups: Middle East = Gulf states, Iraq, Iran and the Levant; North Africa = "
    "Algeria, Libya, Egypt, Tunisia, Morocco; Caspian (gas only) = Azerbaijan, "
    "Kazakhstan, Turkmenistan, Georgia; other countries = every other origin, the "
    "unspecified ones included (France does not publish the origin of its imports, "
    "e.g. of its LNG). Oil: crude and petroleum products; domestic production {ref} = "
    "Eurostat 2024 crude + NGL (the latest balance; NGL count as oil in Eurostat and in "
    "the forecasts); net imports 2025 of the EU27 (Cyprus and Malta under 1 %). "
    "Security view (third chart, as the oil statistics of the imports table): Norway "
    "and the UK supply only their surplus (production minus their own use) times the "
    "share of their exports going to the EU; the UK, a net importer, supplies nothing "
    "and the rest of the net imports comes from the other groups in their {ref} "
    "proportions; Norway's surplus follows its production forecast. Black line: the EU "
    "region's demand of the fuel: {ref} = production + net imports (statistics, stock "
    "changes left out), horizons = the run's fossil supply of the region (domestic + "
    "imports - exports; biomethane, synthetic and bio fuels not counted). Where the line "
    "runs below the top of the stack, the suppliers above it are no longer needed."
)


def phaseout(ctx, node: str, section) -> Html | None:
    """Gas chart, oil chart, then the method note."""
    figs = [fig for fuel, security in (("gas", False), ("oil", False), ("oil", True))
            if (fig := _figure(ctx, fuel, security)) is not None]
    if not figs:
        return None
    plotly = ctx.config.output.plotly
    body = "".join(figure_to_html(f, plotly=plotly) for f in figs)
    note = NOTE.format(ref=reference.year(ctx))
    return Html(body + f'<p class="p2h-note">{html.escape(note)}</p>')
