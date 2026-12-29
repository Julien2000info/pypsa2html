"""The modern report: one page per region (each country, the whole modelled region and,
when every EU member is modelled, the EU), drawn in the browser from a data file.

Two steps, both without manual work, so a workflow rule can run them at the end of a run:

1. :mod:`.collect` reads the solved networks through the pypsa2html extractors and writes
   one JSON file per region (``data/<code>.json``): every number of the page.
2. :mod:`.render` writes ``<code>.html`` (charts, data tables, downloads) and
   ``<code>_tables.ods`` from those files. It needs neither PyPSA nor the networks.

``python -m pypsa2html.modern build --config pypsa2html.yaml --out <folder>`` runs both.
Structure and rules: ``docs/MODERN_REPORT.md``.
"""

SCHEMA = 1
