"""Pure-Python LaTeX math-to-SVG rendering using ziamath (zero TeX Live dependency)."""

from __future__ import annotations

import re

import ziamath

from svgbob_mcp.models import validate_css_color

MAX_LATEX_CHARS = 2_000
MAX_INLINE_LATEX_CHARS = 500
MAX_LATEX_LABELS_PER_DIAGRAM = 20
LATEX_LANGUAGES: tuple[str, ...] = ("latex", "tex", "math")

_DANGEROUS_MACRO_RE = re.compile(
    r"\\(?:href|url|style|class|cssId|html|require|input|include|write|openin|openout|read)\b",
    re.IGNORECASE,
)

# Match single-dollar inline math spans on one line (not $$, not escaped \$).
_INLINE_DOLLAR_RE = re.compile(r"(?<![\\$])\$(?!\$)([^\n$]{1,500}?)(?<!\\)\$(?!\$)")

_SVG_ATTR_NUM_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)")
_SVG_OPEN_TAG_RE = re.compile(r"<svg\b([^>]*)>", re.IGNORECASE)
_SVG_CLOSE_TAG_RE = re.compile(r"</svg\s*>", re.IGNORECASE)


class LatexRenderError(RuntimeError):
    """Raised when a LaTeX expression fails validation or rendering."""


def _validate_latex_input(latex: str, max_chars: int = MAX_LATEX_CHARS) -> str:
    if not isinstance(latex, str) or not latex.strip():
        raise LatexRenderError("LaTeX expression must be a non-empty string.")
    if len(latex) > max_chars:
        raise LatexRenderError(
            f"LaTeX expression exceeds maximum allowed size of {max_chars} characters."
        )
    if _DANGEROUS_MACRO_RE.search(latex):
        raise LatexRenderError("LaTeX expression contains a disallowed macro.")
    return latex.strip()


def _extract_attr(attrs: str, name: str) -> str | None:
    match = re.search(rf'\b{re.escape(name)}\s*=\s*"([^"]*)"', attrs)
    return match.group(1) if match else None


def _parse_number(raw: str | None) -> float | None:
    if not raw:
        return None
    match = _SVG_ATTR_NUM_RE.search(raw)
    return float(match.group(1)) if match else None


def _namespace_svg_ids(svg_inner: str, prefix: str) -> str:
    """Prefix internal symbol/clipPath/def IDs so multiple LaTeX SVGs never collide."""
    ids = set(re.findall(r'\bid="([^"]+)"', svg_inner))
    if not ids:
        return svg_inner
    result = svg_inner
    for old_id in sorted(ids, key=len, reverse=True):
        new_id = f"{prefix}_{old_id}"
        result = result.replace(f'id="{old_id}"', f'id="{new_id}"')
        result = result.replace(f'href="#{old_id}"', f'href="#{new_id}"')
        result = result.replace(f"url(#{old_id})", f"url(#{new_id})")
    return result


def render_latex_to_svg(
    latex: str,
    *,
    display: bool = True,
    color: str | None = None,
    background: str | None = None,
    font_size: int | None = None,
) -> str:
    """Render a LaTeX math expression to standalone SVG markup via ziamath."""
    cleaned = _validate_latex_input(latex)
    safe_color = validate_css_color(color, "color") or "black"
    safe_bg = validate_css_color(background, "background")
    if font_size is not None and not (4 <= font_size <= 200):
        raise LatexRenderError("font_size must be between 4 and 200.")
    size = float(font_size) if font_size is not None else (18.0 if display else 14.0)

    try:
        rendered = ziamath.Latex(
            cleaned,
            size=size,
            color=safe_color,
            inline=not display,
        ).svg()
    except Exception as exc:
        raise LatexRenderError(f"Failed to render LaTeX expression: {exc}") from exc

    svg = rendered.strip()
    if "<svg" not in svg:
        raise LatexRenderError("LaTeX renderer did not produce valid SVG output.")

    if safe_bg:
        match = _SVG_OPEN_TAG_RE.search(svg)
        if match:
            attrs = match.group(1)
            view_box = _extract_attr(attrs, "viewBox")
            if view_box:
                parts = view_box.split()
                if len(parts) == 4:
                    x, y, w, h = parts
                    rect = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{safe_bg}"/>'
                else:
                    rect = f'<rect width="100%" height="100%" fill="{safe_bg}"/>'
            else:
                rect = f'<rect width="100%" height="100%" fill="{safe_bg}"/>'
            insert_at = match.end()
            svg = svg[:insert_at] + rect + svg[insert_at:]

    return svg


def _make_same_length_token(index: int, target_len: int) -> str:
    """Create a unique alphanumeric token preserving exact ASCII box alignment."""
    core = f"ZM{index}M"
    if len(core) >= target_len:
        return core
    pad = "Q" * (target_len - len(core) - 1)
    return f"{core}{pad}Z"


def substitute_inline_latex_placeholders(diagram: str) -> tuple[str, list[tuple[str, str]]]:
    """Replace inline ``$...$`` math spans in ASCII diagrams with aligned placeholders.

    Returns ``(modified_diagram, [(placeholder_token, latex_expr), ...])``.
    """
    replacements: list[tuple[str, str]] = []

    def _replace(match: re.Match[str]) -> str:
        expr = match.group(1).strip()
        if not expr:
            return match.group(0)
        if len(expr) > MAX_INLINE_LATEX_CHARS:
            raise LatexRenderError(
                f"Inline LaTeX label exceeds maximum of {MAX_INLINE_LATEX_CHARS} characters."
            )
        if len(replacements) >= MAX_LATEX_LABELS_PER_DIAGRAM:
            raise LatexRenderError(
                f"Diagram exceeds maximum of {MAX_LATEX_LABELS_PER_DIAGRAM} inline LaTeX labels."
            )
        _validate_latex_input(expr, max_chars=MAX_INLINE_LATEX_CHARS)
        token = _make_same_length_token(len(replacements), len(match.group(0)))
        replacements.append((token, expr))
        return token

    modified = _INLINE_DOLLAR_RE.sub(_replace, diagram)
    return modified, replacements


def inject_latex_into_svgbob_svg(
    svg: str,
    replacements: list[tuple[str, str]],
    *,
    color: str | None = None,
    font_size: int | None = None,
) -> str:
    """Replace placeholder ``<text>`` nodes in an svgbob SVG with nested LaTeX SVGs."""
    if not replacements:
        return svg

    target_font_size = font_size if font_size is not None else 14
    result = svg

    for idx, (token, expr) in enumerate(replacements):
        math_svg = render_latex_to_svg(
            expr,
            display=False,
            color=color,
            font_size=target_font_size,
        )
        open_match = _SVG_OPEN_TAG_RE.search(math_svg)
        close_match = _SVG_CLOSE_TAG_RE.search(math_svg)
        if not open_match or not close_match:
            raise LatexRenderError(f"Invalid SVG produced for inline LaTeX: {expr}")

        attrs = open_match.group(1)
        view_box = _extract_attr(attrs, "viewBox") or ""
        width = _parse_number(_extract_attr(attrs, "width")) or float(target_font_size * 2)
        height = _parse_number(_extract_attr(attrs, "height")) or float(target_font_size)
        inner = _namespace_svg_ids(math_svg[open_match.end() : close_match.start()], f"m{idx}")

        vb_attr = f' viewBox="{view_box}"' if view_box else ""

        text_pattern = re.compile(
            rf'<text\s+[^>]*?x="([+-]?\d+(?:\.\d+)?)"[^>]*?y="([+-]?\d+(?:\.\d+)?)"[^>]*>'
            rf"{re.escape(token)}</text>"
        )

        def _swap(m: re.Match[str], _w=width, _h=height, _vb=vb_attr, _inner=inner) -> str:
            x = float(m.group(1))
            y = float(m.group(2))
            # Align LaTeX baseline near svgbob's text baseline y.
            top_y = y - (_h * 0.78)
            return (
                f'<svg x="{x:g}" y="{top_y:.2f}" width="{_w:.2f}" height="{_h:.2f}"{_vb}>'
                f"{_inner}</svg>"
            )

        updated, count = text_pattern.subn(_swap, result, count=1)
        if count > 0:
            result = updated

    return result
