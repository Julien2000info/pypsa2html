# The modern report (`pypsa2html.modern`)

A results report for any sector-coupled PyPSA-Eur run: one page per country, one for all
modelled countries and one for the EU when every member is modelled (Malta and Cyprus may be
missing: PyPSA-Eur has no network for them). Pages are made without manual work at the end
of a run, and a new report **follows the structure below** unless a change is asked for;
a change of structure is made here first, then in the code.

## Make it

```bash
# networks -> data/<region>.json (needs PyPSA and the solved networks)
python -m pypsa2html.modern collect --config pypsa2html.yaml --out <folder> [--root <dir>] [--only BE FR]
# data -> <region>.html, <region>_tables.ods, index.html (seconds; no PyPSA, no networks)
python -m pypsa2html.modern render --out <folder> [--only BE]
# both
python -m pypsa2html.modern build --config pypsa2html.yaml --out <folder>
```

The config is an ordinary pypsa2html config (`scenarios`, `model.network_pattern`, optionally
`model.reference` for the statistics year). With no country groups in it, the regions come
from the `country` and `location` columns of the buses. Cost: about 40 s per region once the
networks are loaded; an EU28 3-hourly run with three horizons, ~30 regions, about 20 min and
~7 GB of memory.

Each page is one HTML file (data, CSS and script inside; Plotly 2.35 from its CDN), so the
folder can be copied to any web server.

## Pages: tabs and charts

| Tab | Charts (id) |
|---|---|
| Overview | key figures (`kpis`): final energy (energy use), renewable shares, electricity generation, electricity in final energy, net CO2, PV and wind capacity; first and last year, change, sparkline |
| Final demand | `fe_cube`: final energy by sector, by carrier, carriers of one sector, sectors of one carrier; ambient heat optional |
| Electricity | `res_share` (gross final energy and RES-E, Eurostat SHARES), `el_supply` (generation by technology + net imports), `el_final` (electricity in final use by sector), `el_share_sector` (electricity share per sector) |
| Capacities | `cap_power` / `out_power` (PV rooftop / ground, wind on / offshore, nuclear with its optimised-or-fixed flag, gas plants, electrolysers, battery power), `cap_storage` / `out_storage` (batteries, hydrogen, methanol, ammonia, hydro, gas, thermal) |
| Energy flows | `sankey_energy` |
| Emissions | `ghg_total` (net, before removals, removals), `ghg_sector`, `sankey_co2` |
| Heat | `heat_buildings`: residential and tertiary heat by technology; the pie of a year adds a second pie of district heating by source |
| Method | definitions and the sources of the statistics year |

A chart without data for a region is left out; a tab without charts too.

## Rules of every chart

- **Evolution over the years: stacked areas**, with buttons for the pie of one year
  ("All years" / each year). Values between two modelled years are straight lines.
- **Order**: stacked areas and bars from the largest series (bottom) to the smallest, set by
  the first year (the statistics year when present), ties by the next years; the same order
  in every year and view. A pair of panels (capacity, then output) keeps the capacity order.
- **Pies**: largest to smallest, clockwise from noon. Negative values (removals) are listed
  under the pie, not drawn.
- **Statistics year** first when the statistics file has the value, under a grey band labelled
  with `model.reference.label`. Sources in the Method tab.
- Under each chart: a note (scope, definition, anything that may surprise), an optional
  info icon, the **data table of what is shown** (the current view), **PNG and PDF**
  downloads of the chart as shown (region and title in the image).
- One **.ods spreadsheet per page** with every table (no time series).
- Colours: a carrier or technology keeps its palette colour (`tech_colors.csv`) everywhere;
  sector and carrier colours are set in `collect.py` (`SECTORS`, `CARRIERS`, `GHG`).

## Data file

`data/meta.json`: project, run, scenario, horizons, statistics year and sources, regions,
time resolution. `data/<code>.json`: `{"schema": 1, "region": {...}, "charts": {id: spec}}`.
A spec has `id, title, unit, kind, years, stats, series, note, info`; a series is
`{name, color, values}` aligned on `years` (`null` = no value). Kinds: `mix`, `lines`,
`panels` (`panels: [{id, title, unit, flag, years, series, stats, keep_order}]`), `cube`
(`sectors`, `carriers`, `cube[year][sector][carrier]`), `sankey` (`frames` per year:
`nodes`, `links`), `kpis` (`rows`). The page script (`assets/report.js`) draws each kind.

## Statistics year

Optional long CSV (`model.reference.file`): `node, table, row, year, value, unit, source`.
Tables read: `indicator.fec_matrix` (rows `carrier>sector`, pypsa2html codes),
`balance.electricity` (rows `supply:<carrier>` / `withdrawal:<carrier>`, MWh),
`indicator.res_share` (`overall`, `electricity`, %), `indicator.ghg_sector` (GHG sector codes,
Mt), `network_capacity.power` / `.storage` (rows of `POWER_PANELS` / `STORAGE_PANELS`, MW /
MWh). In the CAN Europe project the file is made by PATEX_PyPSA
`scripts/build_statistics_2025.py`.
