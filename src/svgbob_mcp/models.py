"""Pydantic schemas for svgbob-mcp tools.

Typed models give MCP clients full JSON Schema output definitions and produce
clean TypeScript interfaces and structuredContent for Cloudflare Code Mode.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

OutputMode = Literal["inline_svg", "svg_file", "data_uri"]
TextOutputMode = Literal["inline_svg", "data_uri"]
BlockKind = Literal["svgbob", "latex"]

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_NAMED_COLOR_RE = re.compile(r"^[a-zA-Z]{1,32}$")
_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
_ALPHA = r"(?:0|1|0?\.\d+|100%|\d{1,2}(?:\.\d+)?%)"
_FUNC_COLOR_RE = re.compile(
    rf"^(?:"
    rf"rgb\([ \t]*{_NUM}%?[ \t]*,[ \t]*{_NUM}%?[ \t]*,[ \t]*{_NUM}%?[ \t]*\)|"
    rf"rgba\([ \t]*{_NUM}%?[ \t]*,[ \t]*{_NUM}%?[ \t]*,[ \t]*{_NUM}%?[ \t]*,[ \t]*{_ALPHA}[ \t]*\)|"
    rf"hsl\([ \t]*{_NUM}(?:deg|rad|turn)?[ \t]*,[ \t]*{_NUM}%[ \t]*,[ \t]*{_NUM}%[ \t]*\)|"
    rf"hsla\([ \t]*{_NUM}(?:deg|rad|turn)?[ \t]*,[ \t]*{_NUM}%[ \t]*,"
    rf"[ \t]*{_NUM}%[ \t]*,[ \t]*{_ALPHA}[ \t]*\)"
    rf")$",
    re.IGNORECASE,
)
_FONT_FAMILY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9 ,._-]{0,79}$")


def validate_css_color(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if (
        _HEX_COLOR_RE.fullmatch(cleaned)
        or _NAMED_COLOR_RE.fullmatch(cleaned)
        or _FUNC_COLOR_RE.fullmatch(cleaned)
    ):
        return cleaned
    raise ValueError(
        f"Invalid {field_name}: must be a CSS named color, hex (#rgb/#rgba/#rrggbb/#rrggbbaa), "
        "or rgb()/rgba()/hsl()/hsla() value."
    )


class RenderOptions(BaseModel):
    """Optional styling flags supported by the svgbob 0.7.x CLI.

    All string fields are validated against strict allowlists to prevent
    SVG/CSS style injection and CLI flag injection.
    """

    background: str | None = Field(
        default=None,
        description="Backdrop background fill color (default in svgbob: 'white').",
    )
    fill_color: str | None = Field(
        default=None,
        description="Fill color for solid shapes (default in svgbob: 'black').",
    )
    font_family: str | None = Field(
        default=None,
        description="Font family for text labels (default in svgbob: 'arial').",
    )
    font_size: int | None = Field(
        default=None,
        ge=4,
        le=200,
        description="Font size in pixels (default in svgbob: 14, range: 4-200).",
    )
    scale: float | None = Field(
        default=None,
        gt=0,
        le=20.0,
        allow_inf_nan=False,
        description="Scale factor for dimensions, font size, and stroke width (default: 1).",
    )
    stroke_color: str | None = Field(
        default=None,
        description="Stroke color for lines and shapes (default in svgbob: 'black').",
    )
    stroke_width: float | None = Field(
        default=None,
        gt=0,
        le=50.0,
        allow_inf_nan=False,
        description="Stroke width for lines and shapes (default in svgbob: 2).",
    )

    @field_validator("background")
    @classmethod
    def validate_background(cls, value: str | None) -> str | None:
        return validate_css_color(value, "background")

    @field_validator("fill_color")
    @classmethod
    def validate_fill_color(cls, value: str | None) -> str | None:
        return validate_css_color(value, "fill_color")

    @field_validator("stroke_color")
    @classmethod
    def validate_stroke_color(cls, value: str | None) -> str | None:
        return validate_css_color(value, "stroke_color")

    @field_validator("font_family")
    @classmethod
    def validate_font_family(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not _FONT_FAMILY_RE.fullmatch(cleaned):
            raise ValueError(
                "Invalid font_family: only letters, digits, spaces, commas, dots, "
                "underscores, and hyphens are allowed, and it must start with an alphanumeric."
            )
        return cleaned


class RenderSvgResult(BaseModel):
    """Result of rendering a single ASCII/Unicode diagram to SVG."""

    svg: str = Field(description="Rendered SVG markup.")
    char_count: int = Field(description="Number of characters in the SVG output.")
    line_count: int = Field(description="Number of lines in the SVG output.")
    svgbob_bin: str | None = Field(
        default=None,
        description="Path to the svgbob executable used (omitted in remote mode).",
    )


class RenderLatexResult(BaseModel):
    """Result of rendering a standalone LaTeX math expression to SVG."""

    svg: str = Field(description="Rendered standalone SVG markup.")
    char_count: int = Field(description="Number of characters in the SVG output.")
    line_count: int = Field(description="Number of lines in the SVG output.")
    display: bool = Field(description="True for display (block) math, false for inline math.")
    engine: str = Field(description="LaTeX SVG rendering engine used.")


class MarkdownBlock(BaseModel):
    """Metadata and source for a fenced svgbob or LaTeX code block in Markdown."""

    index: int = Field(description="1-based index of the block within the document.")
    kind: BlockKind = Field(
        default="svgbob",
        description="Block type: 'svgbob' for ASCII/Unicode diagrams or 'latex' for math blocks.",
    )
    language: str = Field(
        description="Normalized fence language tag (e.g. 'svgbob', 'bob', 'latex', 'tex', 'math')."
    )
    info_string: str = Field(description="Raw info string following the opening fence.")
    start_line: int = Field(description="1-based line number of the opening fence.")
    end_line: int = Field(description="1-based line number of the closing fence.")
    source: str = Field(description="Raw source content inside the fence.")


class RenderedBlockInfo(BaseModel):
    """Per-block rendering summary."""

    index: int = Field(description="1-based index of the block within the document.")
    kind: BlockKind = Field(
        default="svgbob",
        description="Block type: 'svgbob' or 'latex'.",
    )
    language: str = Field(description="Normalized fence language tag.")
    start_line: int = Field(description="1-based line number of the opening fence in input.")
    end_line: int = Field(description="1-based line number of the closing fence in input.")
    output_mode: OutputMode = Field(description="How the rendered SVG was embedded.")
    svg_path: str | None = Field(
        default=None,
        description="Output SVG file path when output_mode is 'svg_file'.",
    )
    svg_bytes: int = Field(description="UTF-8 byte length of the rendered SVG.")


class ListBlocksResult(BaseModel):
    """Result of listing fenced svgbob/LaTeX blocks in Markdown."""

    source: str = Field(description="File path or '<text>' for inline Markdown input.")
    block_count: int = Field(description="Number of matching fenced blocks found.")
    blocks: list[MarkdownBlock] = Field(description="Extracted fenced svgbob/LaTeX blocks.")


class RenderMarkdownResult(BaseModel):
    """Result of rendering svgbob/LaTeX blocks inside a Markdown document."""

    markdown: str = Field(description="Transformed Markdown content.")
    blocks_found: int = Field(description="Number of matching fenced blocks found.")
    blocks_rendered: int = Field(description="Number of blocks rendered to SVG.")
    output_mode: OutputMode = Field(description="Embedding mode used.")
    keep_source: bool = Field(
        description="Whether original fenced source blocks were kept with idempotent markers."
    )
    written_path: str | None = Field(
        default=None,
        description="Path written on disk, or null for text mode, no-op, or dry_run.",
    )
    dry_run: bool = Field(description="True when disk writes were skipped.")
    blocks: list[RenderedBlockInfo] = Field(description="Summary for each rendered block.")


class EnvCheckResult(BaseModel):
    """Availability check for the local svgbob executable."""

    available: bool = Field(description="True if a usable svgbob binary was found.")
    binary_path: str | None = Field(
        default=None,
        description="Resolved path to svgbob (omitted in remote mode).",
    )
    version: str | None = Field(default=None, description="Reported svgbob version string.")
    install_hint: str | None = Field(
        default=None,
        description="Installation instructions when svgbob is not available.",
    )
