"""Tests for the MCP server tools, error handling, remote mode, and Code Mode compatibility."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from svgbob_mcp.server import create_server, mcp

JS_IDENTIFIER_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


async def test_tools_are_codemode_compatible() -> None:
    tools = await mcp.list_tools()
    tool_names = {tool.name for tool in tools}
    assert tool_names == {
        "render_svg",
        "render_latex_svg",
        "list_markdown_blocks",
        "render_markdown_text",
        "render_markdown_file",
        "check_svgbob_env",
    }

    for tool in tools:
        assert JS_IDENTIFIER_RE.match(tool.name), f"Tool name not JS-safe: {tool.name}"
        assert tool.input_schema is not None
        assert tool.output_schema is not None, f"Missing output schema for {tool.name}"
        props = tool.input_schema.get("properties", {})
        for prop_name, prop_schema in props.items():
            assert prop_schema.get("description"), f"Missing description on {tool.name}.{prop_name}"

    file_tool = next(t for t in tools if t.name == "render_markdown_file")
    assert file_tool.annotations is not None
    assert file_tool.annotations.destructive_hint is True


async def test_check_svgbob_env_structured_output() -> None:
    result = await mcp.call_tool("check_svgbob_env", {})
    structured = getattr(result, "structured_content", None)
    assert structured is not None
    assert structured["available"] is True
    assert structured["binary_path"] is not None
    assert "svgbob" in (structured["version"] or "").lower()


async def test_check_svgbob_env_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SVGBOB_BIN", raising=False)
    monkeypatch.setenv("PATH", "")
    result = await mcp.call_tool("check_svgbob_env", {})
    structured = getattr(result, "structured_content", None)
    assert structured is not None
    assert structured["available"] is False
    assert structured["install_hint"] is not None


async def test_render_svg_structured_output() -> None:
    result = await mcp.call_tool("render_svg", {"diagram": "+---+\n| Z |\n+---+\n"})
    structured = getattr(result, "structured_content", None)
    assert structured is not None
    assert structured["svg"].startswith("<svg")
    assert structured["char_count"] == len(structured["svg"])
    assert structured["line_count"] >= 1


async def test_list_and_render_markdown_text_and_file_tools(tmp_path: Path) -> None:
    md = "```svgbob\n+---+\n| M |\n+---+\n```\n"
    md_file = tmp_path / "note.md"
    md_file.write_text(md, encoding="utf-8")

    listed = await mcp.call_tool("list_markdown_blocks", {"markdown_text": md})
    listed_data = getattr(listed, "structured_content", None)
    assert listed_data is not None
    assert listed_data["block_count"] == 1

    listed_file = await mcp.call_tool("list_markdown_blocks", {"file_path": str(md_file)})
    listed_file_data = getattr(listed_file, "structured_content", None)
    assert listed_file_data is not None
    assert listed_file_data["block_count"] == 1

    rendered = await mcp.call_tool(
        "render_markdown_text",
        {"markdown_text": md, "keep_source": True},
    )
    rendered_data = getattr(rendered, "structured_content", None)
    assert rendered_data is not None
    assert rendered_data["blocks_rendered"] == 1
    assert "<svg" in rendered_data["markdown"]
    assert "```svgbob" in rendered_data["markdown"]

    file_rendered = await mcp.call_tool(
        "render_markdown_file",
        {"file_path": str(md_file), "keep_source": True, "dry_run": False},
    )
    file_data = getattr(file_rendered, "structured_content", None)
    assert file_data is not None
    assert file_data["written_path"] == str(md_file.resolve())
    assert "<svg" in md_file.read_text(encoding="utf-8")


async def test_tool_errors_surface_actionable_messages() -> None:
    with pytest.raises(ToolError, match="exactly one"):
        await mcp.call_tool("list_markdown_blocks", {})

    with pytest.raises(ToolError, match="not found"):
        await mcp.call_tool("list_markdown_blocks", {"file_path": "/nonexistent/doc.md"})


async def test_remote_mode_disables_file_tools_and_redacts_paths() -> None:
    remote_server = create_server(remote_mode=True)
    tools = await remote_server.list_tools()
    tool_names = {tool.name for tool in tools}
    assert "render_markdown_file" not in tool_names

    with pytest.raises(ToolError, match="disabled in remote mode"):
        await remote_server.call_tool("list_markdown_blocks", {"file_path": "/etc/passwd"})

    env = await remote_server.call_tool("check_svgbob_env", {})
    env_data = getattr(env, "structured_content", None)
    assert env_data is not None
    assert env_data["binary_path"] is None

    svg = await remote_server.call_tool("render_svg", {"diagram": "+---+\n| R |\n+---+\n"})
    svg_data = getattr(svg, "structured_content", None)
    assert svg_data is not None
    assert svg_data["svgbob_bin"] is None


async def test_remote_mode_sanitizes_host_paths_in_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    remote_server = create_server(remote_mode=True)
    monkeypatch.setenv("SVGBOB_BIN", "/secret/host/path/svgbob")
    with pytest.raises(ToolError) as exc_info:
        await remote_server.call_tool("render_svg", {"diagram": "+-+\n"})
    assert "/secret/host/path" not in str(exc_info.value)
