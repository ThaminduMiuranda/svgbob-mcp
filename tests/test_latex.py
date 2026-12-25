"""Tests for LaTeX math-to-SVG rendering and integration with svgbob & MCP."""

from __future__ import annotations

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from svgbob_mcp.latex import (
    LatexRenderError,
    render_latex_to_svg,
    substitute_inline_latex_placeholders,
)
from svgbob_mcp.markdown import extract_svgbob_blocks, render_markdown
from svgbob_mcp.renderer import render_ascii_to_svg
from svgbob_mcp.server import create_server, mcp


def test_render_latex_to_svg_display_and_options() -> None:
    svg = render_latex_to_svg(
        r"\int_0^\infty e^{-x^2}\,dx = \frac{\sqrt{\pi}}{2}",
        display=True,
        color="#1e293b",
        background="#ffffff",
        font_size=20,
    )
    assert svg.startswith("<svg")
    assert "</svg>" in svg
    assert 'fill="#ffffff"' in svg


@pytest.mark.parametrize(
    "bad_macro",
    [
        r"\href{javascript:alert(1)}{x}",
        r"\url{https://evil.example}",
        r"\require{html}",
        r"\style{color:red}{x}",
        r"\input{/etc/passwd}",
    ],
)
def test_render_latex_blocks_dangerous_macros(bad_macro: str) -> None:
    with pytest.raises(LatexRenderError, match="disallowed macro"):
        render_latex_to_svg(bad_macro)


def test_render_latex_rejects_css_xss_color() -> None:
    with pytest.raises(ValueError, match="Invalid color"):
        render_latex_to_svg("x^2", color="red;}</style><script>alert(1)</script>")


def test_substitute_inline_latex_preserves_length_and_ignores_escaped() -> None:
    diagram = "+-------------+\n|  $E = mc^2$ |\n|  \\$5 cost   |\n+-------------+"
    modified, replacements = substitute_inline_latex_placeholders(diagram)
    assert len(replacements) == 1
    assert replacements[0][1] == "E = mc^2"
    assert r"\$5 cost" in modified
    assert len(modified.splitlines()[1]) == len(diagram.splitlines()[1])


def test_render_svg_embeds_inline_latex_and_respects_flag() -> None:
    diagram = "+-------------+\n|  $E = mc^2$ |\n+-------------+"
    with_math, _ = render_ascii_to_svg(diagram, render_latex=True)
    assert with_math.count("<svg") == 2
    assert "ZM0M" not in with_math

    without_math, _ = render_ascii_to_svg(diagram, render_latex=False)
    assert without_math.count("<svg") == 1
    assert "E = mc^2" in without_math or "mc^2" in without_math


def test_markdown_mixed_svgbob_and_latex_blocks_idempotent() -> None:
    md = (
        "```svgbob\n"
        "+----------+\n"
        "| $x + 1$  |\n"
        "+----------+\n"
        "```\n\n"
        "```latex\n"
        "a^2 + b^2 = c^2\n"
        "```\n"
    )
    blocks = extract_svgbob_blocks(md)
    assert len(blocks) == 2
    assert blocks[0].kind == "svgbob"
    assert blocks[1].kind == "latex"

    # include_latex=False skips latex blocks
    bob_only = extract_svgbob_blocks(md, include_latex=False)
    assert len(bob_only) == 1

    first = render_markdown(md, output_mode="inline_svg", keep_source=True)
    assert first.blocks_rendered == 2
    assert first.markdown.count("<!-- svgbob-mcp:start -->") == 2
    assert first.markdown.count("<svg") >= 3

    second = render_markdown(first.markdown, output_mode="inline_svg", keep_source=True)
    assert second.markdown == first.markdown


async def test_mcp_render_latex_tool_and_tool_counts() -> None:
    local_tools = {t.name for t in await mcp.list_tools()}
    assert "render_latex_svg" in local_tools
    assert len(local_tools) == 6

    remote_tools = {t.name for t in await create_server(remote_mode=True).list_tools()}
    assert "render_latex_svg" in remote_tools
    assert "render_markdown_file" not in remote_tools
    assert len(remote_tools) == 5

    res = await mcp.call_tool("render_latex_svg", {"latex": "E = mc^2", "display": True})
    sc = getattr(res, "structured_content", None)
    assert sc is not None
    assert sc["svg"].startswith("<svg")
    assert sc["engine"] == "ziamath"

    with pytest.raises(ToolError, match="disallowed macro"):
        await mcp.call_tool("render_latex_svg", {"latex": r"\href{javascript:alert(1)}{x}"})
