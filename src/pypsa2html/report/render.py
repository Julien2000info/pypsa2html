"""HTML assembly: figures + narrative -> pages -> a navigable site."""

from __future__ import annotations

import datetime
import html
import logging
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from .. import __version__

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).parent / "templates"

#: Pinned so a page rendered today keeps rendering the same way tomorrow.
PLOTLY_CDN = '<script src="https://cdn.plot.ly/plotly-2.35.2.min.js" charset="utf-8"></script>'


def _env() -> Environment:
    return Environment(
        loader=FileSystemLoader(TEMPLATE_DIR),
        autoescape=select_autoescape(default=False),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


_TEMPLATE = None


def report_template():
    """Plotly's default look on a white plot area: horizontal grey grid lines only.

    Applied as the figure's template, so a chart that sets its own background,
    grid or zero line keeps it (user, 2026-12-02: no blue-grey plot area).
    """
    global _TEMPLATE
    if _TEMPLATE is None:
        import plotly.graph_objects as go
        import plotly.io as pio

        template = go.layout.Template(pio.templates["plotly"])
        template.layout.plot_bgcolor = "white"
        grid = "#e3e3e3"
        template.layout.xaxis.showgrid = False
        template.layout.xaxis.zerolinecolor = "#b0b0b0"
        template.layout.xaxis.linecolor = "#b0b0b0"
        template.layout.xaxis.showline = True
        template.layout.yaxis.gridcolor = grid
        template.layout.yaxis.zerolinecolor = "#b0b0b0"
        _TEMPLATE = template
    return _TEMPLATE


def figure_to_html(fig, *, plotly: str = "cdn", first_on_page: bool = False) -> str:
    """Serialise a plotly figure to an embeddable fragment.

    The plotly bundle is emitted at most once per page (by the template for
    ``cdn``, by the first figure for ``inline``).  The legacy tool passed
    ``include_plotlyjs='cdn'`` on every call, so a costs page loaded the 3 MB
    bundle five times.
    """
    fig.update_layout(template=report_template())
    include = False
    if plotly == "inline" and first_on_page:
        include = True
    return fig.to_html(
        full_html=False,
        include_plotlyjs=include,
        config={"displaylogo": False, "responsive": True},
    )


@dataclass
class RenderedSection:
    id: str
    title: str
    body: str
    description: str = ""

    def to_html(self) -> str:
        desc = f'<div class="p2h-desc">{self.description}</div>' if self.description else ""
        return (
            f'<section class="p2h-section" id="{html.escape(self.id, quote=True)}">'
            f"<h2>{html.escape(self.title)}</h2>{desc}"
            f'<div class="p2h-chart">{self.body}</div>'
            f"</section>"
        )


def missing_section(section, reason: str) -> RenderedSection:
    """Placeholder for a section whose inputs were unavailable.

    The legacy tool raised ``NameError`` from the page-assembly code whenever a
    chart was switched off or its input file was missing.  A visible, named
    placeholder is more useful than a crash and than a silent gap.
    """
    logger.warning("section %s skipped: %s", section.id, reason)
    return RenderedSection(
        id=section.id,
        title=section.title,
        body=f'<div class="p2h-missing">Not available: {html.escape(reason)}</div>',
    )


def render_page(
    *,
    page,
    manifest,
    sections: list[RenderedSection],
    node,
    nodes,
    scenario,
    project,
    plotly: str = "cdn",
    scenario_note: str = "",
    file_tag: str | None = None,
    subtitle: str = "",
    links: list[dict] | None = None,
    footer: str | None = None,
    aggregate_pages=frozenset(),
    parents: dict | None = None,
    page_nodes: dict | None = None,
) -> str:
    """Render one HTML page.

    A page belongs to one report -- a scenario's, or the comparison -- and
    links only within it: there is no scenario dropdown, because a scenario
    report built alone cannot know which other reports exist (D24).
    ``file_tag`` is the last part of every file name (the scenario name, or
    the comparison's ``compare.name``); ``links`` are extra entries of the top
    bar (``{label, href}``), e.g. "Compare scenarios"; ``footer`` replaces the
    default "scenario <label>" footer text (HTML).
    """
    tag = file_tag or scenario.name
    parents = dict(parents or {})
    aggregate_pages = set(aggregate_pages or ())
    page_nodes = {k: list(v) for k, v in (page_nodes or {}).items() if v}

    def target(p) -> str:
        # a page built for groups only is reached through the node's group
        code = node.code
        if p.id in aggregate_pages and not node.aggregate:
            code = parents.get(code, code)
        # a page built for listed nodes only is reached through the first of them
        if p.id in page_nodes and code not in page_nodes[p.id]:
            code = page_nodes[p.id][0]
        return p.filename(code, tag)

    nav = [
        {
            "id": p.id,
            "title": p.title,
            "href": target(p),
            "shared": p.shared,
        }
        for p in manifest
    ]
    if page.id in aggregate_pages:
        # the region selector lists only the nodes this page exists for
        nodes = [n for n in nodes if n.aggregate]
    if page.id in page_nodes:
        nodes = [n for n in nodes if n.code in page_nodes[page.id]]
    if footer is None:
        footer = f"scenario <strong>{html.escape(str(scenario.label))}</strong>"
    template = _env().get_template("page.html.j2")
    return template.render(
        project=project,
        page={"id": page.id, "title": page.title, "shared": page.shared,
              "sections": list(page.sections)},
        manifest=nav,
        sections=[{"id": s.id, "title": s.title} for s in sections],
        main_content="\n".join(s.to_html() for s in sections),
        node=node,
        nodes=list(nodes),
        scenario=scenario,
        file_tag=tag,
        subtitle=subtitle,
        links=list(links or []),
        footer=footer,
        plotly_js=PLOTLY_CDN if plotly == "cdn" else "",
        scenario_note=scenario_note,
        version=__version__,
        generated_at=datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    )


def write_index(out_dir: Path, target: str) -> Path:
    """Write an ``index.html`` that redirects to the landing page.

    The legacy site had no entry point at all: which page you landed on
    depended on a ``localStorage`` value and a filename convention replicated
    in three separate places.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "index.html"
    escaped = html.escape(target, quote=True)
    path.write_text(
        "<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
        f"<meta http-equiv='refresh' content='0; url={escaped}'>"
        f"<link rel='canonical' href='{escaped}'>"
        "<title>Redirecting…</title></head>"
        f"<body><p>Redirecting to <a href='{escaped}'>{escaped}</a>.</p></body></html>\n",
        encoding="utf-8",
    )
    return path
