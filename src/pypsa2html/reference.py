"""A statistics year drawn in front of the planning horizons.

Scenario charts compare horizons; readers want to see where the system stands
today.  ``model.reference`` names a year and a long table in the ``summary.csv``
format (``node, table, row, year, value, unit`` plus an optional ``source``)
holding statistics for that year.  Only the tables present in the file get the
extra column; every other chart (costs, prices, dispatch...) stays on the
modelled horizons, so a statistic is never mixed with a model result it does
not describe.

Units are those of :data:`pypsa2html.metrics.TABLE_UNITS` (MW, MWh, MWh/year,
TWh/year for indicators, Mt for emission indicators): the file is read back
exactly like a summary, so a row means the same thing in both.

Charts add the column with :func:`prepend_columns` (technology x year tables)
or :func:`prepend_row` (indicator frames, year x code).  Each call records the
table on the context; :func:`take_used` lets the section builder mark the
figure and print the sources under it.
"""

from __future__ import annotations

import html
import logging
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

_FRAME_KEY = ("reference", "frame")
_USED_KEY = ("reference", "used")


def _config(ctx):
    model = getattr(getattr(ctx, "config", None), "model", None)
    return getattr(model, "reference", None)


def year(ctx) -> int | None:
    """The reference year, or ``None`` when the feature is off."""
    ref = _config(ctx)
    if ref is None or ref.year is None or not ref.file:
        return None
    return int(ref.year)


def label(ctx) -> str:
    ref = _config(ctx)
    return getattr(ref, "label", None) or "statistics"


def frame(ctx) -> pd.DataFrame | None:
    """The whole reference table (cached), or ``None`` when off or unreadable."""
    if year(ctx) is None:
        return None
    files = ctx._files
    if _FRAME_KEY not in files:
        path = Path(_config(ctx).file)
        if not path.is_absolute():
            path = Path(ctx.config.root) / path
        try:
            raw = pd.read_csv(path, dtype={"node": str, "table": str, "row": str})
        except FileNotFoundError:
            logger.warning("model.reference.file %s not found; no reference year", path)
            raw = None
        if raw is not None:
            missing = {"node", "table", "row", "value"} - set(raw.columns)
            if missing:
                raise ValueError(f"{path}: reference table lacks column(s) {sorted(missing)}")
            if "year" in raw.columns:
                raw = raw.loc[pd.to_numeric(raw["year"], errors="coerce") == year(ctx)]
            raw = raw.assign(value=pd.to_numeric(raw["value"], errors="coerce"))
            if "source" not in raw.columns:
                raw["source"] = ""
            raw["source"] = raw["source"].fillna("").astype(str)
        files[_FRAME_KEY] = raw
    return files[_FRAME_KEY]


def values(ctx, node: str, key: str) -> pd.Series | None:
    """``row -> value`` of one table for one node, or ``None`` if not in the file."""
    data = frame(ctx)
    if data is None or data.empty:
        return None
    rows = data.loc[(data["node"] == str(node)) & (data["table"] == key)]
    if rows.empty:
        return None
    return rows.groupby("row", sort=False)["value"].sum()


def sources(ctx, node: str, keys) -> list[str]:
    """Distinct ``source`` texts of the given tables for one node, file order."""
    data = frame(ctx)
    if data is None or data.empty:
        return []
    rows = data.loc[(data["node"] == str(node)) & data["table"].isin(list(keys))]
    out: list[str] = []
    for text in rows["source"]:
        for part in str(text).split(" | "):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    return out


def _mark_used(ctx, key: str) -> None:
    ctx._files.setdefault(_USED_KEY, set()).add(key)


def take_used(ctx) -> set[str]:
    """Tables a builder drew with the reference column since the last call."""
    return ctx._files.pop(_USED_KEY, set())


def prepend_columns(ctx, node: str, key: str, table: pd.DataFrame | None,
                    *, scale: float = 1.0) -> pd.DataFrame | None:
    """Put the reference year as the first column of a ``rows x year`` table.

    Non-zero rows of the reference absent from the table are added (zero in the
    modelled years); rows of the table absent from the reference read zero in
    the reference year.  ``scale`` converts the file's unit to the table's.
    Idempotent: a table that already has the column is returned unchanged.
    """
    ref_year = year(ctx)
    if ref_year is None or table is None:
        return table
    column = str(ref_year)
    if column in [str(c) for c in table.columns]:
        return table
    series = values(ctx, node, key)
    if series is None:
        return table
    series = series * scale
    # a zero row the scenario does not have (e.g. tracking PV in a run without it)
    # would only add an empty legend entry
    series = series.loc[(series != 0) | series.index.isin(table.index)]
    out = table.reindex(table.index.union(series.index, sort=False)).fillna(0.0)
    out.insert(0, column, series.reindex(out.index).fillna(0.0).astype(float))
    _mark_used(ctx, key)
    return out


def prepend_row(ctx, node: str, key: str, frame_: pd.DataFrame | None,
                *, scale: float = 1.0) -> pd.DataFrame | None:
    """Put the reference year as the first row of a ``year x code`` frame."""
    if year(ctx) is None or frame_ is None:
        return frame_
    series = values(ctx, node, key)
    if series is None:
        return frame_
    return prepend_row_values(ctx, frame_, series * scale, key)


def prepend_row_values(ctx, frame_: pd.DataFrame | None, series: pd.Series,
                       key: str) -> pd.DataFrame | None:
    """:func:`prepend_row` with the values already in hand (``code -> value``)."""
    ref_year = year(ctx)
    if ref_year is None or frame_ is None:
        return frame_
    if ref_year in [int(i) for i in frame_.index]:
        return frame_
    columns = frame_.columns.union(series.index, sort=False)
    out = frame_.reindex(columns=columns).fillna(0.0)
    row = pd.DataFrame([series.reindex(columns).fillna(0.0).values], index=[ref_year],
                       columns=columns)
    out = pd.concat([row, out])
    out.index.name = frame_.index.name
    _mark_used(ctx, key)
    return out


def note_html(ctx, node: str, keys) -> str:
    """One line under a chart: what the reference column is and where it comes from."""
    ref_year = year(ctx)
    if ref_year is None or not keys:
        return ""
    found = sources(ctx, node, keys)
    text = f"{ref_year}: {label(ctx)}, not a model result"
    if found:
        text += ". Sources: " + "; ".join(found)
    return f'<p class="p2h-reference-note">{html.escape(text)}.</p>'


def mark_figure(ctx, fig) -> None:
    """Shade the reference year on every x-axis of a plotly figure that shows it.

    A categorical axis gets its category order pinned with the reference year
    first, so the shading sits on the right bar whatever the trace order.
    """
    ref_year = year(ctx)
    if ref_year is None or fig is None or not hasattr(fig, "data"):
        return
    ref = str(ref_year)
    axes: dict[str, dict] = {}
    for trace in fig.data:
        xs = getattr(trace, "x", None)
        if xs is None or getattr(trace, "type", "") == "pie":
            continue
        entry = axes.setdefault(getattr(trace, "xaxis", None) or "x",
                                {"categories": [], "numeric": True})
        for v in xs:
            if not (isinstance(v, (int, float)) and not isinstance(v, bool)):
                entry["numeric"] = False
            if str(v) not in entry["categories"]:
                entry["categories"].append(str(v))
    for axis, entry in axes.items():
        if ref not in entry["categories"]:
            continue
        yref = axis.replace("x", "y") + " domain"
        if entry["numeric"]:
            # from the year to halfway to the next one: the axis range stays the data's
            later = sorted(float(c) for c in entry["categories"] if float(c) > ref_year)
            x0, x1 = ref_year, (ref_year + later[0]) / 2 if later else ref_year + 1
        else:
            order = [ref] + [c for c in entry["categories"] if c != ref]
            name = "xaxis" + axis[1:]
            fig.layout[name].update(categoryorder="array", categoryarray=order, type="category")
            x0, x1 = -0.5, 0.5
        fig.add_shape(type="rect", xref=axis, yref=yref, x0=x0, x1=x1, y0=0, y1=1,
                      fillcolor="rgba(128,128,128,0.12)", line={"width": 0}, layer="below")
        fig.add_annotation(x=(x0 + x1) / 2, y=1, xref=axis, yref=yref, text=label(ctx),
                           showarrow=False, yanchor="top",
                           font={"size": 10, "color": "#666"})
