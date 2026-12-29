"""HTML pages and spreadsheets of the modern report, from the data files of :mod:`.collect`.

Writes ``<code>.html`` per region (single file: data, CSS and script inside; Plotly from
its CDN), ``<code>_tables.ods`` (every table of the page, without time series) and
``index.html`` (the EU page if there is one, else the whole region). Needs no network
files and no PyPSA: rerun it alone after a change of the page design.
"""

from __future__ import annotations

import html
import io
import json
import logging
import re
import zipfile
from pathlib import Path

logger = logging.getLogger(__name__)

ASSETS = Path(__file__).parent / "assets"
PLOTLY = '<script src="https://cdn.plot.ly/plotly-2.35.2.min.js" charset="utf-8"></script>'

#: tabs: id, title, lead text, charts in page order
TABS = (
    ("overview", "Overview",
     "Headline figures of the scenario for {region}, from the {stats} statistics to {last}. "
     "Each tab shows one topic; every chart has its data table and can be downloaded.",
     ("kpis",)),
    ("demand", "Final demand",
     "Energy delivered to the final users: buildings, industry, transport, agriculture. Choose "
     "the view: by sector, by carrier, the carriers of one sector or the sectors using one "
     "carrier; then all years as a stacked area, or the pie of one year.",
     ("fe_cube",)),
    ("electricity", "Electricity",
     "Renewable shares, how electricity is generated and who uses it.",
     ("res_share", "el_supply", "el_final", "el_share_sector")),
    ("capacities", "Capacities",
     "Installed capacity of the main technologies and how much energy they deliver in a year.",
     ("cap_power", "out_power", "cap_storage", "out_storage")),
    ("flows", "Energy flows",
     "The energy system in one picture: from primary sources to final demand.",
     ("sankey_energy",)),
    ("emissions", "Emissions",
     "CO2 emissions of the energy system and industrial processes, by sector, and where the "
     "carbon goes.",
     ("ghg_total", "ghg_sector", "sankey_co2")),
    ("heat", "Heat",
     "How residential and tertiary buildings are heated, and what feeds the district heating "
     "networks.",
     ("heat_buildings",)),
)


def _about(meta: dict, region: dict) -> str:
    horizons = meta.get("horizons", [])
    stats = meta.get("stats_year")
    rows = [
        ("Region", region["label"]),
        ("Scenario", meta.get("scenario") or meta.get("run", "")),
        ("Modelled years", ", ".join(map(str, horizons))),
        ("First year of the charts", f"{stats}: {meta.get('stats_label', 'statistics')}" if stats else "–"),
        ("Time resolution", f"{meta['resolution_h']:g} h ({meta.get('snapshots', '?')} time steps), "
                            f"weather year {meta.get('weather_year', '?')}" if meta.get("resolution_h") else "–"),
        ("Model", "PyPSA-Eur (sector-coupled, myopic)"),
        ("Run", meta.get("run", "")),
        ("Report made", meta.get("made", "")),
    ]
    return "<dl class='about'>" + "".join(
        f"<div><dt>{html.escape(k)}</dt><dd>{html.escape(str(v))}</dd></div>" for k, v in rows) + "</dl>"


METHOD = """
<h3>What the figures are</h3>
<ul>
<li><b>Modelled years.</b> Each modelled year is one optimisation of the whole energy system
(investment and hourly operation over a full weather year), taking the capacities built in the
previous years as given (myopic foresight). Values between two modelled years are drawn as straight
lines: they are not modelled.</li>
<li><b>First year: statistics.</b> When the statistics file has a value, the charts start with
the latest statistics year (grey band), so the path from today reads at a glance. A series without
a statistic starts at the first modelled year. The sources are listed below.</li>
<li><b>Final energy.</b> Energy delivered to final users, per sector and carrier. Electricity
includes the charging of electric vehicles. Ambient heat captured by heat pumps is optional (not
final energy in Eurostat's balances). Industry feedstock (non-energy use) is its own sector.</li>
<li><b>Renewable share.</b> Eurostat SHARES method of the Renewable Energy Directive: renewable
electricity, heat and fuels over gross final energy consumption, no multipliers, aviation capped
at 6.18 %.</li>
<li><b>Capacities.</b> Power plants and batteries on their electric output, electrolysers on their
electricity input; storage in energy (GWh). "Optimised" means the model chose the capacity; a
fixed fleet is an input of the scenario.</li>
<li><b>Emissions.</b> CO2 of energy use and industrial processes, international aviation and
shipping included; inventory convention for biogenic CO2 (not counted when emitted, counted as a
removal when stored, kept in products or exported in fuels).</li>
<li><b>Regions.</b> A country page sums the country's model regions; "All modelled countries"
sums every region; the EU page sums the EU members in the model (Malta and Cyprus are not in
PyPSA-Eur). Trade between regions appears as imports and exports on a country page and cancels
out on the pages of larger regions.</li>
</ul>
<h3>Reproduce</h3>
<p>The pages are made without manual work at the end of a run:
<code>python -m pypsa2html.modern build --config pypsa2html.yaml --out &lt;folder&gt;</code>
(pypsa2html, module <code>modern</code>). The spreadsheet holds every table of the page.</p>
"""


def _sources(meta: dict) -> str:
    items = meta.get("sources") or []
    if not items:
        return ""
    li = "".join(f"<li><b>{html.escape(s['table'])}</b>: " + "; ".join(html.escape(t) for t in s["sources"])
                 + "</li>" for s in items)
    return f"<h3>Statistics behind the first year</h3><ul>{li}</ul>"


def page(meta: dict, payload: dict) -> str:
    region = payload["region"]
    charts = payload["charts"]
    horizons = meta.get("horizons") or [""]
    stats = meta.get("stats_year") or horizons[0]
    navs, secs = [], []
    for tid, title, lead, ids in TABS:
        present = [c for c in ids if c in charts]
        if not present:
            continue
        navs.append(f'<a href="#{tid}">{html.escape(title)}</a>')
        body = "".join(f'<div data-id="{c}"></div>' for c in present)
        extra = ""
        if tid == "overview":
            extra = f"<div class='card'><h3>About this page</h3>{_about(meta, region)}</div>"
        text = lead.format(region=html.escape(region["label"]), stats=stats, last=horizons[-1])
        secs.append(f'<section class="tab" id="tab-{tid}"><h2>{html.escape(title)}</h2>'
                    f'<p class="lead">{text}</p>{body}{extra}</section>')
    navs.append('<a href="#method">Method</a>')
    secs.append(f'<section class="tab" id="tab-method"><h2>Method and sources</h2>'
                f'<div class="card method">{METHOD}{_sources(meta)}</div></section>')
    options = []
    groups = {"eu": "Regions", "all": "Regions", "country": "Countries"}
    current = None
    for r in meta["regions"]:
        g = groups[r["kind"]]
        if g != current:
            if current:
                options.append("</optgroup>")
            options.append(f'<optgroup label="{g}">')
            current = g
        sel = " selected" if r["code"] == region["code"] else ""
        options.append(f'<option value="{html.escape(r["code"])}"{sel}>{html.escape(r["label"])}</option>')
    options.append("</optgroup>")
    data = json.dumps({"meta": {k: meta[k] for k in ("stats_year", "stats_label", "horizons") if k in meta},
                       "region": region, "charts": charts}, separators=(",", ":"))
    data = data.replace("</", "<\\/")
    title = f"{region['label']}: energy system results"
    sub = " · ".join(x for x in (meta.get("scenario") or meta.get("run"),
                                 f"{stats}–{horizons[-1]}") if x)
    return PAGE.format(
        title=html.escape(title), brand=html.escape(meta.get("project") or "PyPSA-Eur results"),
        h1=html.escape(region["label"]), sub=html.escape(sub), options="".join(options),
        ods=html.escape(f"{region['code']}_tables.ods"), nav="".join(navs), main="".join(secs),
        css=(ASSETS / "report.css").read_text(), js=(ASSETS / "report.js").read_text(),
        data=data, plotly=PLOTLY, run=html.escape(meta.get("run", "")), made=html.escape(meta.get("made", "")))


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>{plotly}<style>{css}</style></head><body>
<header class="top"><div class="wrap"><p class="brand">{brand}</p><h1>{h1}</h1><p class="sub">{sub}</p>
<div class="actions"><label>Region <select id="region">{options}</select></label>
<a class="btn" href="{ods}" download>Download all tables (.ods)</a></div></div></header>
<nav class="tabs"><div class="wrap">{nav}</div></nav>
<main class="wrap">{main}</main>
<footer class="wrap">PyPSA-Eur results, report made with pypsa2html on {made}. Run {run}.</footer>
<script type="application/json" id="report-data">{data}</script>
<script>{js}</script>
</body></html>
"""


# -- spreadsheet ------------------------------------------------------------------------------

def tables(payload: dict) -> list[tuple[str, list[str], list[tuple[str, str, list]]]]:
    """``[(title, columns, [(row, unit, values)])]`` of every chart, page order."""
    out = []
    charts = payload["charts"]
    order = [c for _t, _n, _l, ids in TABS for c in ids if c in charts]
    for cid in order:
        c = charts[cid]
        kind = c["kind"]
        if kind in ("mix", "lines"):
            rows = [(s["name"], c["unit"], s["values"]) for s in c["series"]]
            if kind == "mix":
                rows.append(("Total", c["unit"], [sum(s["values"][i] or 0 for s in c["series"])
                                                  for i in range(len(c["years"]))]))
                drill = c.get("drill")
                if drill:
                    rows += [(f"{drill['series']}: {s['name']}", c["unit"], s["values"])
                             for s in drill["series_list"]]
            out.append((c["title"], c["years"], rows))
        elif kind == "panels":
            cols = sorted({y for p in c["panels"] for y in p["years"]})
            rows = []
            for p in c["panels"]:
                for s in p["series"]:
                    vals = [s["values"][p["years"].index(y)] if y in p["years"] else None for y in cols]
                    name = p["title"] if len(p["series"]) == 1 else f"{p['title']}: {s['name']}"
                    rows.append((name + (f" ({p['flag']})" if p.get("flag") else ""), p["unit"], vals))
            out.append((c["title"], cols, rows))
        elif kind == "cube":
            rows = []
            for si, s in enumerate(c["sectors"]):
                for ci, k in enumerate(c["carriers"]):
                    vals = [c["cube"][yi][si][ci] for yi in range(len(c["years"]))]
                    if any(v for v in vals):
                        rows.append((f"{s['name']} | {k['name']}", c["unit"], vals))
            out.append((c["title"] + " by sector and carrier", c["years"], rows))
        elif kind == "sankey":
            years = c["years"]
            links: dict[str, list] = {}
            for yi, f in enumerate(c["frames"]):
                lab = f["nodes"]["label"]
                for k, (s, t, v) in enumerate(zip(f["links"]["source"], f["links"]["target"], f["links"]["value"])):
                    name = f"{lab[s]} -> {lab[t]}"
                    links.setdefault(name, [0.0] * len(years))[yi] += v
            out.append((c["title"], years, [(k, c["unit"], v) for k, v in links.items()]))
        elif kind == "kpis":
            years = c["years"]
            out.append((c["title"], years, [(r["label"], r["unit"], [r["values"].get(str(y), r["values"].get(y))
                                                                     for y in years]) for r in c["rows"]]))
    return out


ODS_XMLNS = " ".join(f'xmlns:{k}="urn:oasis:names:tc:opendocument:xmlns:{v}:1.0"' for k, v in (
    ("office", "office"), ("table", "table"), ("text", "text"), ("style", "style"),
    ("fo", "xsl-fo-compatible")))
ODS_STYLES = (
    '<office:automatic-styles>'
    '<style:style style:name="wide" style:family="table-column"><style:table-column-properties '
    'style:column-width="11cm"/></style:style>'
    '<style:style style:name="col" style:family="table-column"><style:table-column-properties '
    'style:column-width="2.6cm"/></style:style>'
    '<style:style style:name="bold" style:family="table-cell"><style:text-properties '
    'fo:font-weight="bold"/></style:style></office:automatic-styles>')


def spreadsheet(sheets, about: list[str]) -> bytes:
    """OpenDocument spreadsheet: a contents sheet, then one sheet per table. Written by hand
    (a zip of XML): no extra dependency."""
    def cell(v, style=""):
        s = f' table:style-name="{style}"' if style else ""
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = repr(round(float(v), 6)).removesuffix(".0")
            return (f'<table:table-cell{s} office:value-type="float" office:value="{v}"><text:p>{v}</text:p>'
                    "</table:table-cell>")
        if v is None:
            return "<table:table-cell/>"
        return (f'<table:table-cell{s} office:value-type="string"><text:p>{html.escape(str(v))}</text:p>'
                "</table:table-cell>")

    def row(values, style=""):
        return f"<table:table-row>{''.join(cell(v, style) for v in values)}</table:table-row>"

    def sheet(name, rows, columns):
        return (f'<table:table table:name="{html.escape(name)}"><table:table-column table:style-name="wide"/>'
                f'<table:table-column table:style-name="col" table:number-columns-repeated="{columns}"/>'
                f"{''.join(rows)}</table:table>")

    names = [f"{k:02d} " + re.sub(r"[^\w ,()-]", "", t)[:27].strip() for k, (t, _c, _r) in enumerate(sheets, 1)]
    body = [sheet("Contents", [row([about[0]], "bold"), *(row([a]) for a in about[1:]), row([""]),
                               row(["Table", "Sheet"], "bold"),
                               *(row([t, n]) for n, (t, _c, _r) in zip(names, sheets))], 1)]
    for name, (title, columns, rows) in zip(names, sheets):
        out = [row([title], "bold"), row([""]), row(["", "Unit", *columns], "bold")]
        out += [row([r, u, *vals]) for r, u, vals in rows]
        body.append(sheet(name, out, len(columns) + 1))
    head = '<?xml version="1.0" encoding="UTF-8"?>'
    mime = "application/vnd.oasis.opendocument.spreadsheet"
    content = (f'{head}<office:document-content {ODS_XMLNS} office:version="1.2">{ODS_STYLES}<office:body>'
               f"<office:spreadsheet>{''.join(body)}</office:spreadsheet></office:body></office:document-content>")
    manifest = (f'{head}<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
                f'manifest:version="1.2"><manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
                '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
                "</manifest:manifest>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", mime, zipfile.ZIP_STORED)  # first and uncompressed
        z.writestr("content.xml", content)
        z.writestr("META-INF/manifest.xml", manifest)
    return buf.getvalue()


def render(out_dir: Path, only: list[str] | None = None) -> None:
    out_dir = Path(out_dir)
    meta = json.loads((out_dir / "data" / "meta.json").read_text())
    written = []
    for region in meta["regions"]:
        code = region["code"]
        if only and code not in only:
            continue
        path = out_dir / "data" / f"{code}.json"
        if not path.exists():
            logger.warning("%s: no data file, page skipped", code)
            continue
        payload = json.loads(path.read_text())
        (out_dir / f"{code}.html").write_text(page(meta, payload))
        about = [f"{region['label']}: tables of the report page",
                 f"Scenario: {meta.get('scenario') or meta.get('run', '')}", f"Run: {meta.get('run', '')}",
                 f"First year: {meta.get('stats_year')} ({meta.get('stats_label', 'statistics')}) when available; "
                 "then the modelled years.", f"Made: {meta.get('made', '')}"]
        (out_dir / f"{code}_tables.ods").write_bytes(spreadsheet(tables(payload), about))
        written.append(code)
    landing = next((r["code"] for r in meta["regions"] if (out_dir / f"{r['code']}.html").exists()), None)
    if landing:
        (out_dir / "index.html").write_text(
            f'<!DOCTYPE html><meta charset="utf-8"><meta http-equiv="refresh" content="0; url={landing}.html">'
            f'<title>Report</title><a href="{landing}.html">Open the report</a>')
    logger.info("rendered %d page(s): %s", len(written), " ".join(written))
