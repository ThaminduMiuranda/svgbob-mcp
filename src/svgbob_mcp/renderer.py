"""Subprocess wrapper around the official ivanceras/svgbob CLI."""

from __future__ import annotations

import os
import shutil
import subprocess

from svgbob_mcp.latex import inject_latex_into_svgbob_svg, substitute_inline_latex_placeholders
from svgbob_mcp.models import RenderOptions

MAX_DIAGRAM_CHARS = 50_000

INSTALL_HINT = (
    "Install svgbob via Homebrew (`brew install svgbob`) or Cargo "
    "(`cargo install svgbob_cli --version 0.7.6`), or set SVGBOB_BIN to the binary path."
)


class SvgbobNotFoundError(RuntimeError):
    """Raised when no svgbob binary can be located."""


class SvgbobRenderError(RuntimeError):
    """Raised when svgbob fails to render a diagram."""


def find_svgbob_binary() -> str:
    """Locate the svgbob CLI executable.

    Resolution order:
    1. ``SVGBOB_BIN`` environment variable
    2. ``svgbob`` on ``PATH``
    3. ``svgbob_cli`` on ``PATH``
    """
    env_bin = os.environ.get("SVGBOB_BIN")
    if env_bin:
        resolved = shutil.which(env_bin) or (env_bin if os.path.isfile(env_bin) else None)
        if resolved and os.access(resolved, os.X_OK):
            return resolved
        raise SvgbobNotFoundError(
            f"SVGBOB_BIN is set to '{env_bin}', which is not an executable file. {INSTALL_HINT}"
        )

    for candidate in ("svgbob", "svgbob_cli"):
        found = shutil.which(candidate)
        if found:
            return found

    raise SvgbobNotFoundError(f"svgbob binary not found on PATH. {INSTALL_HINT}")


def get_svgbob_version(binary_path: str, timeout_seconds: float = 5.0) -> str | None:
    """Return the version string printed by ``svgbob --version``."""
    try:
        proc = subprocess.run(
            [binary_path, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    output = (proc.stdout or proc.stderr).strip()
    return output or None


def build_cli_args(binary_path: str, options: RenderOptions | None = None) -> list[str]:
    """Build argument list for svgbob CLI using verified 0.7.x flags."""
    cmd = [binary_path]
    if options is None:
        return cmd

    flag_map: list[tuple[str, str | int | float | None]] = [
        ("--background", options.background),
        ("--fill-color", options.fill_color),
        ("--font-family", options.font_family),
        ("--font-size", options.font_size),
        ("--scale", options.scale),
        ("--stroke-color", options.stroke_color),
        ("--stroke-width", options.stroke_width),
    ]
    for flag, value in flag_map:
        if value is not None:
            cmd.extend([flag, str(value)])

    return cmd


def render_ascii_to_svg(
    diagram: str,
    options: RenderOptions | None = None,
    timeout_seconds: float = 15.0,
    binary_path: str | None = None,
    render_latex: bool = True,
) -> tuple[str, str]:
    """Render an ASCII/Unicode diagram string to SVG via svgbob.

    When ``render_latex=True``, inline ``$...$`` math spans inside the diagram
    are rendered via ziamath and injected as nested SVGs.

    Returns ``(svg_markup, resolved_binary_path)``.
    """
    if len(diagram) > MAX_DIAGRAM_CHARS:
        raise SvgbobRenderError(
            f"Diagram exceeds maximum allowed size of {MAX_DIAGRAM_CHARS} characters."
        )

    replacements: list[tuple[str, str]] = []
    source_for_bob = diagram
    if render_latex:
        source_for_bob, replacements = substitute_inline_latex_placeholders(diagram)

    resolved_bin = binary_path if binary_path is not None else find_svgbob_binary()
    cmd = build_cli_args(resolved_bin, options)

    try:
        proc = subprocess.run(
            cmd,
            input=source_for_bob,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SvgbobRenderError(f"svgbob timed out after {timeout_seconds}s.") from exc
    except OSError as exc:
        raise SvgbobRenderError(f"Failed to execute svgbob at '{resolved_bin}': {exc}") from exc

    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise SvgbobRenderError(f"svgbob failed: {detail}")

    svg = proc.stdout.strip()
    if "<svg" not in svg:
        raise SvgbobRenderError("svgbob exited cleanly but did not produce valid SVG output.")

    if replacements:
        svg = inject_latex_into_svgbob_svg(
            svg,
            replacements,
            color=options.stroke_color if options else None,
            font_size=options.font_size if options else None,
        )

    return svg, resolved_bin
