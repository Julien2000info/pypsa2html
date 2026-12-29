"""Electricity uses: where the electricity generated goes, read on the network balance.

The demands page shows the exogenous electricity loads only (industry, residential and
tertiary, transport, ...). The generation is larger: the system also draws electricity
for electrolysis, heat pumps and resistive heaters, synthetic fuels, carbon capture and
pipeline compression, and loses some in storage and in the grids. This view lists every
withdrawal of the ``balance.electricity`` table (snapshot-weighted, the same table as the
electricity mix) in those groups, so that the bar adds up to the generation plus net
imports (user, 2026-12-03, report review "Data / data structure" item 4).

* storage (battery, home battery, pumped hydro): only the losses, charge - discharge;
* transmission (AC lines, DC links): withdrawal - supply, i.e. net exports plus the
  losses on the node's lines; for the study-wide node, the line losses only;
* the distribution grid link withdraws only its losses (it is a pass-through).
"""

from __future__ import annotations

import fnmatch
import logging

import pandas as pd
import plotly.graph_objects as go

from ..metrics import ContextScenarioData
from .base import CHART_HEIGHT, FONT_SIZE, add_bar_totals, add_chart_data, strip_markup

logger = logging.getLogger(__name__)

#: (label, colour, withdrawal carrier patterns). First match wins; exogenous loads first.
USE_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Industry", "#1f4e79", ("industry electricity",)),
    ("Residential and tertiary (incl. cooling)", "#2e75b6", ("electricity", "electricity cooling")),
    ("Land transport and rail", "#9dc3e6", ("land transport EV*", "BEV charger", "rail electricity")),
    ("Agriculture", "#bdd7ee", ("agriculture electricity",)),
    ("Aviation and shipping", "#deebf7", ("aviation electricity", "shipping electricity")),
    ("Heat pumps", "#e8742a", ("*heat pump*",)),
    ("Resistive heaters", "#f4b183", ("*resistive heater*",)),
    ("Electrolysis", "#bf13a0", ("H2 Electrolysis",)),
    ("Ammonia and synthetic fuels", "#8e6cbf", ("Haber-Bosch", "methanolisation", "Fischer-Tropsch*", "Sabatier*")),
    ("Carbon capture and DAC", "#5b5b5b", ("* CC", "*capture*", "DAC")),
    ("Pipeline compression", "#a5a5a5", ("*pipeline*",)),
)
STORAGE = (
    ("battery charger", "battery discharger"),
    ("home battery charger", "home battery discharger"),
    ("PHS", "PHS"),
)
STORAGE_LABEL = ("Storage losses", "#c00000")
DISTRIBUTION = ("electricity distribution grid",)
DISTRIBUTION_LABEL = ("Distribution grid losses", "#ff7c80")
TRANSMISSION = ("AC", "DC")
TRANSMISSION_LABEL = ("Transmission: net exports and line losses", "#7f6000")
TRANSMISSION_LABEL_SYSTEM = ("Transmission line losses", "#7f6000")
OTHER_LABEL = ("Other", "#d0d0d0")
GENERATION_LABEL = "Generation"
IMPORTS_LABEL = "Generation + net imports"
#: supply rows that are not generation (storage discharge, imports over lines)
NOT_GENERATION = ("AC", "DC", "PHS", "*battery discharger*", "V2G*")


def _group(carrier: str) -> str:
    for label, _colour, patterns in USE_GROUPS:
        if any(fnmatch.fnmatchcase(carrier, p) for p in patterns):
            return label
    return OTHER_LABEL[0]


def electricity_uses_table(ctx, node: str) -> tuple[pd.DataFrame, pd.Series] | None:
    """Electricity uses by group [TWh] (group x year) and the generation [TWh] per year."""
    if getattr(ctx, "scenario", None) is None:  # test contexts without a scenario
        return None
    table = ContextScenarioData(ctx).table(str(node), "balance.electricity")
    if table is None or table.empty:
        return None
    years = [str(y) for y in ctx.year_columns]
    table = table.reindex(columns=years).fillna(0.0) / 1e6  # MWh -> TWh
    labels = pd.Series(table.index.astype(str), index=table.index)

    def row(kind: str, carrier: str) -> pd.Series:
        name = f"{kind}:{carrier}"
        return table.loc[name] if name in table.index else pd.Series(0.0, index=years)

    special = {c for pair in STORAGE for c in pair} | set(DISTRIBUTION) | set(TRANSMISSION)
    withdrawals = table.loc[labels.str.startswith("withdrawal:")]
    carriers = withdrawals.index.str.slice(len("withdrawal:"))
    keep = ~carriers.isin(special)
    uses = withdrawals.loc[keep].groupby(carriers[keep].map(_group)).sum()

    storage = sum((row("withdrawal", c) - row("supply", d) for c, d in STORAGE),
                  pd.Series(0.0, index=years))
    uses.loc[STORAGE_LABEL[0]] = storage.clip(lower=0.0)
    uses.loc[DISTRIBUTION_LABEL[0]] = sum(row("withdrawal", c) for c in DISTRIBUTION)
    lines = sum(row("withdrawal", c) - row("supply", c) for c in TRANSMISSION)
    from ..indicators import _study_wide

    system = _study_wide(ctx, str(node))
    label = (TRANSMISSION_LABEL_SYSTEM if system else TRANSMISSION_LABEL)[0]
    uses.loc[label] = lines.clip(lower=0.0)
    imports = (-lines).clip(lower=0.0)

    supply = table.loc[labels.str.startswith("supply:")]
    s_carriers = supply.index.str.slice(len("supply:"))
    generation = supply.loc[
        [not any(fnmatch.fnmatchcase(c, p) for p in NOT_GENERATION) for c in s_carriers]
    ].sum()
    order = ([g[0] for g in USE_GROUPS] + [STORAGE_LABEL[0], DISTRIBUTION_LABEL[0],
             TRANSMISSION_LABEL[0], TRANSMISSION_LABEL_SYSTEM[0], OTHER_LABEL[0]])
    uses = uses.reindex([o for o in order if o in uses.index])
    uses = uses.loc[(uses.abs() > 1e-9).any(axis=1)]
    uses.attrs["net_imports"] = imports
    return uses, generation


def colours() -> dict[str, str]:
    return ({g[0]: g[1] for g in USE_GROUPS}
            | dict([STORAGE_LABEL, DISTRIBUTION_LABEL, TRANSMISSION_LABEL,
                    TRANSMISSION_LABEL_SYSTEM, OTHER_LABEL]))


def uses(ctx, node: str, section) -> go.Figure | None:
    """Stacked bars of the electricity uses per horizon, the generation as a marker."""
    out = electricity_uses_table(ctx, node)
    if out is None or out[0].empty:
        logger.warning("section %s: nothing to plot for node %s", section.id, node)
        return None
    table, generation = out
    data = table.copy()
    data.loc[GENERATION_LABEL] = generation
    imports = table.attrs.get("net_imports", pd.Series(0.0, index=table.columns))
    if (imports > 1e-6).any():
        data.loc[IMPORTS_LABEL] = imports
    add_chart_data(ctx, node, section.title, section.unit, data.T)
    # every group is kept (no "small items" merge: the point is to see all of them),
    # in a fixed order, the exogenous loads at the bottom
    fig = go.Figure()
    years = [str(c) for c in table.columns]
    for rank, label in enumerate(table.index):
        fig.add_trace(go.Bar(
            x=years, y=table.loc[label].to_numpy(), name=str(label),
            marker_color=colours().get(label, OTHER_LABEL[1]), legendrank=rank,
            hovertemplate="%{y:,.1f} TWh",
        ))
    add_bar_totals(fig, table, section.unit)
    fig.add_trace(go.Scatter(
        x=years, y=generation.reindex(table.columns).to_numpy(), name=GENERATION_LABEL,
        mode="markers", marker={"symbol": "diamond", "size": 11, "color": "#1a1a1a"},
        hovertemplate="Generation: %{y:,.1f} TWh<extra></extra>", legendrank=len(table) + 1,
    ))
    if IMPORTS_LABEL in data.index:
        fig.add_trace(go.Scatter(
            x=years, y=(generation + imports).reindex(table.columns).to_numpy(),
            name=IMPORTS_LABEL, mode="markers",
            marker={"symbol": "diamond-open", "size": 13, "color": "#1a1a1a",
                    "line": {"width": 2}},
            hovertemplate=IMPORTS_LABEL + ": %{y:,.1f} TWh<extra></extra>",
            legendrank=len(table) + 2,
        ))
    fig.update_layout(
        barmode="stack", height=CHART_HEIGHT, font={"size": FONT_SIZE},
        hovermode="x unified", yaxis_title=strip_markup(section.unit),
        legend={"traceorder": "normal"}, legend_title_text="",
        margin={"l": 60, "r": 30, "t": 30, "b": 50},
        xaxis={"tickmode": "array", "tickvals": years, "title": ""},
    )
    return fig
