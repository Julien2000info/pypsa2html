"""``python -m pypsa2html.modern {collect,render,build}``.

    collect  --config pypsa2html.yaml --out DIR [--root ROOT] [--scenario NAME] [--only BE ...]
    render   --out DIR [--only BE ...]            (reads DIR/data, writes DIR/*.html, *.ods)
    build    = collect, then render

``collect`` needs PyPSA and the solved networks; ``render`` needs only the data files.
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import re
import sys
from pathlib import Path


def _context(args):
    from ..config import load_config
    from ..context import build_context
    from .collect import node_overrides

    overrides = {"root": args.root} if args.root else {}
    config = load_config(args.config, overrides or None)
    scenario = args.scenario or config.report_scenarios[0].name
    # one group per country and the EU, from the buses, when the config has no country groups
    if any(re.fullmatch(r"[A-Z]{2}", g.code) for g in config.nodes.groups):
        return build_context(config, scenario)
    import pypsa

    from ..networks import discover_horizons

    results = config.results_dir(scenario)
    horizons = config.model.planning_horizons or discover_horizons(
        results, config.model.network_pattern, clusters=config.model.clusters,
        opts=config.model.opts, sector_opts=config.model.sector_opts)
    path = config.model.network_path(results, horizons[0])
    extra = node_overrides(pypsa.Network(str(path)), config.nodes)
    if extra["groups"]:
        groups = [dataclasses.asdict(g) for g in config.nodes.groups] + extra["groups"]
        overrides = {**overrides, "nodes": {"groups": groups}}
        config = load_config(args.config, overrides)
    return build_context(config, scenario)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m pypsa2html.modern", description=__doc__.split("\n\n")[0])
    p.add_argument("command", choices=("collect", "render", "build"))
    p.add_argument("--config", help="pypsa2html YAML of the run (collect, build)")
    p.add_argument("--root", help="override the config's root folder")
    p.add_argument("--scenario", help="scenario of the config (default: the first)")
    p.add_argument("--out", required=True, type=Path, help="report folder")
    p.add_argument("--only", nargs="*", help="region codes (default: every region)")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")
    for noisy in ("pypsa", "matplotlib", "numexpr", "linopy", "pypsa2html.context"):
        logging.getLogger(noisy).setLevel(logging.ERROR)
    import warnings

    warnings.filterwarnings("ignore", category=Warning, module="pandas")
    warnings.filterwarnings("ignore", message=".*fragmented.*")
    if args.command in ("collect", "build"):
        if not args.config:
            p.error("--config is needed to collect")
        from .collect import collect

        collect(_context(args), args.out, args.only)
    if args.command in ("render", "build"):
        from .render import render

        render(args.out, args.only)
    return 0


if __name__ == "__main__":
    sys.exit(main())
