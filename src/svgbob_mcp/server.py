"""Official MCP Python SDK (v2) server definition for svgbob-mcp.

Designed to work cleanly with both standard MCP clients (Claude Desktop,
Cursor, Claude Code) and Cloudflare Code Mode (`@cloudflare/codemode` and
Cloudflare Access MCP Portal):
- Short, JS-identifier-safe tool names (`render_svg`, `render_markdown_text`, ...)
- Typed Pydantic input/output schemas with parameter descriptions for TS codegen
- Full `structuredContent` responses for zero-parsing JS orchestration
- Actionable `ToolError` messages (never masked as `UnexpectedToolError`)
- Optional `--remote` mode that disables disk tools and redacts host paths
- Optional `--allowed-root` confinement for local filesystem tools
- `/health` HTTP route for container and tunnel readiness probes
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from svgbob_mcp import __version__
from svgbob_mcp.latex import LatexRenderError, render_latex_to_svg
from svgbob_mcp.markdown import (
    extract_svgbob_blocks,
    read_markdown_file_safe,
    render_markdown,
    render_markdown_file_on_disk,
    resolve_safe_path,
)
from svgbob_mcp.models import (
    EnvCheckResult,
    ListBlocksResult,
    OutputMode,
    RenderLatexResult,
    RenderMarkdownResult,
    RenderOptions,
    RenderSvgResult,
    TextOutputMode,
)
from svgbob_mcp.renderer import (
    INSTALL_HINT,
    SvgbobNotFoundError,
    SvgbobRenderError,
    find_svgbob_binary,
    get_svgbob_version,
    render_ascii_to_svg,
)

_READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_WRITE_DESTRUCTIVE = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=True,
    idempotentHint=True,
    openWorldHint=False,
)

_EXPECTED_ERRORS = (
    ValueError,
    FileNotFoundError,
    PermissionError,
    TimeoutError,
    SvgbobNotFoundError,
    SvgbobRenderError,
    LatexRenderError,
)


def _format_error(exc: Exception, *, remote_mode: bool) -> str:
    if not remote_mode:
        return str(exc)
    if isinstance(exc, SvgbobNotFoundError):
        return "svgbob binary is unavailable on this server."
    if isinstance(exc, SvgbobRenderError):
        msg = str(exc)
        if "Failed to execute svgbob" in msg:
            return "svgbob failed to execute on this server."
        return msg
    if isinstance(exc, PermissionError):
        msg = str(exc)
        if "disabled in remote mode" in msg:
            return msg
        return "Access denied."
    return str(exc)


def create_server(
    *,
    remote_mode: bool = False,
    allowed_root: Path | None = None,
) -> MCPServer:
    """Construct an MCPServer instance configured for local or remote execution."""
    instructions = (
        "Render ASCII/Unicode diagrams into crisp SVG graphics using ivanceras/svgbob, "
        "either standalone or inside Markdown fenced code blocks (`svgbob` / `bob`). "
        "All tools return structured JSON suitable for Cloudflare Code Mode scripts. "
        "Use `check_svgbob_env` if rendering fails due to a missing svgbob binary."
    )
    if remote_mode:
        instructions += (
            " This server is running in remote mode: filesystem tools are disabled; "
            "pass diagram or Markdown text directly."
        )

    server = MCPServer(
        name="svgbob-mcp",
        version=__version__,
        instructions=instructions,
    )

    @server.custom_route("/health", methods=["GET"])
    async def health(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "version": __version__})

    @server.tool(annotations=_READ_ONLY)
    def render_svg(
        diagram: Annotated[
            str,
            Field(description="ASCII or Unicode diagram source text to render with svgbob."),
        ],
        options: Annotated[
            RenderOptions | None,
            Field(description="Optional validated svgbob CLI styling options."),
        ] = None,
        render_latex: Annotated[
            bool,
            Field(description="Render inline $...$ LaTeX math labels inside the diagram."),
        ] = True,
    ) -> RenderSvgResult:
        """Render a single ASCII/Unicode diagram string into SVG using svgbob."""
        try:
            svg, binary_path = render_ascii_to_svg(
                diagram,
                options=options,
                render_latex=render_latex,
            )
        except _EXPECTED_ERRORS as exc:
            raise ToolError(_format_error(exc, remote_mode=remote_mode)) from exc
        return RenderSvgResult(
            svg=svg,
            char_count=len(svg),
            line_count=len(svg.splitlines()),
            svgbob_bin=None if remote_mode else binary_path,
        )

    @server.tool(annotations=_READ_ONLY)
    def render_latex_svg(
        latex: Annotated[
            str,
            Field(description="LaTeX math expression to render to standalone SVG."),
        ],
        display: Annotated[
            bool,
            Field(description="True for display (block) math style, false for inline math."),
        ] = True,
        color: Annotated[
            str | None,
            Field(description="Optional validated CSS text/symbol color (default: 'black')."),
        ] = None,
        background: Annotated[
            str | None,
            Field(description="Optional validated CSS backdrop color (default: transparent)."),
        ] = None,
        font_size: Annotated[
            int | None,
            Field(ge=4, le=200, description="Font size in pixels (4-200)."),
        ] = None,
    ) -> RenderLatexResult:
        """Render a standalone LaTeX math expression into SVG using ziamath."""
        try:
            svg = render_latex_to_svg(
                latex,
                display=display,
                color=color,
                background=background,
                font_size=font_size,
            )
        except _EXPECTED_ERRORS as exc:
            raise ToolError(_format_error(exc, remote_mode=remote_mode)) from exc
        return RenderLatexResult(
            svg=svg,
            char_count=len(svg),
            line_count=len(svg.splitlines()),
            display=display,
            engine="ziamath",
        )

    @server.tool(annotations=_READ_ONLY)
    def list_markdown_blocks(
        markdown_text: Annotated[
            str | None,
            Field(
                description=(
                    "Inline Markdown content to inspect. Provide exactly one of "
                    "'markdown_text' or 'file_path'."
                )
            ),
        ] = None,
        file_path: Annotated[
            str | None,
            Field(
                description=(
                    "Path to a Markdown file on disk (disabled in remote mode). "
                    "Provide exactly one of 'markdown_text' or 'file_path'."
                )
            ),
        ] = None,
        languages: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Fence language tags to match "
                    "(default: ['svgbob', 'bob', 'latex', 'tex', 'math'])."
                )
            ),
        ] = None,
        include_latex: Annotated[
            bool,
            Field(description="Also match fenced latex/tex/math blocks."),
        ] = True,
    ) -> ListBlocksResult:
        """List fenced svgbob/LaTeX code blocks found in Markdown text or a Markdown file."""
        try:
            if (markdown_text is None) == (file_path is None):
                raise ValueError("Provide exactly one of 'markdown_text' or 'file_path'.")

            if file_path is not None:
                if remote_mode:
                    raise PermissionError(
                        "file_path is disabled in remote mode; pass markdown_text instead."
                    )
                resolved = resolve_safe_path(file_path, allowed_root)
                if not resolved.is_file():
                    raise FileNotFoundError(f"Markdown file not found: {resolved}")
                text = read_markdown_file_safe(resolved)
                source = str(resolved)
            else:
                text = markdown_text or ""
                source = "<text>"

            blocks = extract_svgbob_blocks(
                text,
                languages=languages,
                include_latex=include_latex,
            )
        except _EXPECTED_ERRORS as exc:
            raise ToolError(_format_error(exc, remote_mode=remote_mode)) from exc

        return ListBlocksResult(
            source=source,
            block_count=len(blocks),
            blocks=blocks,
        )

    @server.tool(annotations=_READ_ONLY)
    def render_markdown_text(
        markdown_text: Annotated[
            str,
            Field(description="Markdown document containing fenced svgbob/bob blocks."),
        ],
        output_mode: Annotated[
            TextOutputMode,
            Field(description="How to embed rendered SVG: 'inline_svg' or 'data_uri'."),
        ] = "inline_svg",
        keep_source: Annotated[
            bool,
            Field(
                description=(
                    "Preserve the original fenced code block and wrap rendered output "
                    "in idempotent <!-- svgbob-mcp:start/end --> markers."
                )
            ),
        ] = False,
        options: Annotated[
            RenderOptions | None,
            Field(description="Optional validated svgbob CLI styling options."),
        ] = None,
        languages: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Fence language tags to match "
                    "(default: ['svgbob', 'bob', 'latex', 'tex', 'math'])."
                )
            ),
        ] = None,
        include_latex: Annotated[
            bool,
            Field(description="Also render fenced latex/tex/math blocks and inline $...$ labels."),
        ] = True,
    ) -> RenderMarkdownResult:
        """Render fenced svgbob/LaTeX blocks in a Markdown string and return updated Markdown."""
        try:
            return render_markdown(
                markdown_text=markdown_text,
                output_mode=output_mode,
                keep_source=keep_source,
                options=options,
                languages=languages,
                dry_run=True,
                include_latex=include_latex,
            )
        except _EXPECTED_ERRORS as exc:
            raise ToolError(_format_error(exc, remote_mode=remote_mode)) from exc

    if not remote_mode:

        @server.tool(annotations=_WRITE_DESTRUCTIVE)
        def render_markdown_file(
            file_path: Annotated[
                str,
                Field(description="Input Markdown file path on disk."),
            ],
            output_path: Annotated[
                str | None,
                Field(
                    description=(
                        "Optional output Markdown path. Defaults to overwriting file_path in place."
                    )
                ),
            ] = None,
            output_mode: Annotated[
                OutputMode,
                Field(description="Embedding mode: 'inline_svg', 'svg_file', or 'data_uri'."),
            ] = "inline_svg",
            assets_dir: Annotated[
                str | None,
                Field(
                    description=(
                        "Directory for generated .svg files in 'svg_file' mode "
                        "(default: <output_dir>/assets/svgbob)."
                    )
                ),
            ] = None,
            keep_source: Annotated[
                bool,
                Field(
                    description=(
                        "Preserve original ASCII blocks followed by idempotent "
                        "<!-- svgbob-mcp:start/end --> markers."
                    )
                ),
            ] = False,
            dry_run: Annotated[
                bool,
                Field(description="Preview rendered output without writing files."),
            ] = False,
            options: Annotated[
                RenderOptions | None,
                Field(description="Optional validated svgbob CLI styling options."),
            ] = None,
            languages: Annotated[
                list[str] | None,
                Field(
                    description=(
                        "Fence language tags to match "
                        "(default: ['svgbob', 'bob', 'latex', 'tex', 'math'])."
                    )
                ),
            ] = None,
            include_latex: Annotated[
                bool,
                Field(
                    description="Also render fenced latex/tex/math blocks and inline $...$ labels."
                ),
            ] = True,
        ) -> RenderMarkdownResult:
            """Render fenced svgbob/LaTeX blocks in a Markdown file on disk.

            Defaults overwrite ``file_path`` in place and replace source blocks
            unless ``keep_source=True`` or ``dry_run=True`` is specified.
            """
            try:
                return render_markdown_file_on_disk(
                    file_path=file_path,
                    output_path=output_path,
                    output_mode=output_mode,
                    assets_dir=assets_dir,
                    keep_source=keep_source,
                    dry_run=dry_run,
                    options=options,
                    languages=languages,
                    allowed_root=allowed_root,
                    include_latex=include_latex,
                )
            except _EXPECTED_ERRORS as exc:
                raise ToolError(_format_error(exc, remote_mode=remote_mode)) from exc

    @server.tool(annotations=_READ_ONLY)
    def check_svgbob_env() -> EnvCheckResult:
        """Check whether the local svgbob executable is installed and runnable."""
        try:
            binary_path = find_svgbob_binary()
        except SvgbobNotFoundError:
            return EnvCheckResult(
                available=False,
                binary_path=None,
                version=None,
                install_hint=INSTALL_HINT,
            )

        version = get_svgbob_version(binary_path)
        return EnvCheckResult(
            available=True,
            binary_path=None if remote_mode else binary_path,
            version=version,
            install_hint=None,
        )

    return server


mcp = create_server()
