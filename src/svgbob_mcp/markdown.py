"""Markdown fenced-block parser and idempotent svgbob renderer."""

from __future__ import annotations

import base64
import errno
import os
import re
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from svgbob_mcp.latex import LATEX_LANGUAGES, render_latex_to_svg
from svgbob_mcp.models import (
    BlockKind,
    MarkdownBlock,
    OutputMode,
    RenderedBlockInfo,
    RenderMarkdownResult,
    RenderOptions,
)
from svgbob_mcp.renderer import find_svgbob_binary, render_ascii_to_svg

DEFAULT_LANGUAGES: tuple[str, ...] = ("svgbob", "bob")
RENDERED_START = "<!-- svgbob-mcp:start -->"
RENDERED_END = "<!-- svgbob-mcp:end -->"
MAX_BLOCKS_PER_DOC = 50
MAX_MARKDOWN_BYTES = 1_048_576  # 1 MiB
MAX_DOCUMENT_RENDER_SECONDS = 30.0
DEFAULT_BLOCK_TIMEOUT_SECONDS = 10.0

# Per CommonMark 4.5, opening fences may only be indented by 0-3 spaces (not tabs).
_OPEN_FENCE_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
_UNSAFE_FILE_STEM_RE = re.compile(r"[/\\<>\x00-\x1f\x7f]")


@dataclass(frozen=True)
class _ParsedFence:
    block: MarkdownBlock
    start_idx: int  # 0-based index into splitlines list
    end_idx: int  # 0-based inclusive index of closing fence line


def resolve_safe_path(path: str | Path, allowed_root: Path | None = None) -> Path:
    """Resolve ``path`` and enforce ``allowed_root`` confinement when set."""
    resolved = Path(path).expanduser().resolve()
    if allowed_root is not None:
        root = allowed_root.expanduser().resolve()
        if not resolved.is_relative_to(root):
            raise PermissionError(f"Path '{resolved}' is outside allowed root '{root}'.")
    return resolved


def read_markdown_file_safe(path: Path, max_bytes: int = MAX_MARKDOWN_BYTES) -> str:
    """Safely read a regular Markdown file without following final symlinks."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PermissionError(f"Refusing to follow symlink: {path}") from exc
        raise FileNotFoundError(f"Markdown file not found: {path}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Refusing to read non-regular file: {path}")
        if st.st_size > max_bytes:
            raise ValueError(f"Markdown file exceeds maximum allowed size of {max_bytes} bytes.")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            data = fh.read(max_bytes + 1)
    finally:
        os.close(fd)

    if len(data) > max_bytes:
        raise ValueError(f"Markdown file exceeds maximum allowed size of {max_bytes} bytes.")
    return data.decode("utf-8")


def _atomic_write_text(path: Path, content: str) -> None:
    """Atomically write UTF-8 text to a regular file via temp file + fsync + replace."""
    if path.exists():
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Refusing to overwrite non-regular file: {path}")

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _validate_markdown_size(markdown_text: str) -> None:
    size = len(markdown_text.encode("utf-8"))
    if size > MAX_MARKDOWN_BYTES:
        raise ValueError(
            f"Markdown text ({size} bytes) exceeds maximum allowed size "
            f"of {MAX_MARKDOWN_BYTES} bytes."
        )


def _validate_file_stem(file_stem: str) -> str:
    if not file_stem or file_stem in {".", ".."} or ".." in file_stem:
        raise ValueError("Invalid file_stem: must not be empty or contain path traversal.")
    if _UNSAFE_FILE_STEM_RE.search(file_stem):
        raise ValueError(
            "Invalid file_stem: must not contain path separators, angle brackets, "
            "or control characters."
        )
    return file_stem


def _is_closing_fence(line: str, fence_char: str, min_length: int) -> bool:
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3:
        return False
    pattern = rf"^{re.escape(fence_char)}{{{min_length},}}[ \t]*$"
    return re.match(pattern, stripped) is not None


def _strip_leading_indent(line: str, indent: int) -> str:
    if indent <= 0:
        return line
    removed = 0
    while removed < indent and removed < len(line) and line[removed] == " ":
        removed += 1
    return line[removed:]


def _sanitize_svg_for_markdown(svg: str) -> str:
    """Remove blank lines inside SVG so CommonMark HTML blocks stay intact.

    svgbob 0.7.x emits blank lines inside ``<style>`` blocks, which prematurely
    terminates CommonMark/GFM HTML blocks and breaks inline SVG rendering.
    """
    return "\n".join(line for line in svg.splitlines() if line.strip())


def _format_markdown_link_dest(dest: str) -> str:
    return quote(dest, safe="/-._~")


def _normalize_languages(
    languages: tuple[str, ...] | list[str] | None,
    include_latex: bool = True,
) -> tuple[str, ...]:
    if languages is None:
        return DEFAULT_LANGUAGES + LATEX_LANGUAGES if include_latex else DEFAULT_LANGUAGES
    normalized = tuple(lang.strip().lower() for lang in languages if lang.strip())
    if not normalized:
        raise ValueError("languages must contain at least one non-empty language tag.")
    return normalized


def _block_kind_for_language(language: str) -> BlockKind:
    return "latex" if language in LATEX_LANGUAGES else "svgbob"


def _split_lines_preserving_unicode(text: str) -> tuple[list[str], str, bool]:
    line_ending = "\r\n" if "\r\n" in text else "\n"
    normalized = text.replace("\r\n", "\n")
    had_trailing_newline = normalized.endswith("\n")
    lines = normalized.split("\n")
    if had_trailing_newline:
        lines.pop()
    return lines, line_ending, had_trailing_newline


def _parse_fences(
    lines: list[str],
    languages: tuple[str, ...],
) -> list[_ParsedFence]:
    allowed = set(languages)
    results: list[_ParsedFence] = []
    i = 0
    total = len(lines)
    block_index = 0

    while i < total:
        match = _OPEN_FENCE_RE.match(lines[i])
        if not match:
            i += 1
            continue

        opening_indent = len(match.group(1))
        fence = match.group(2)
        info_string = match.group(3).strip()
        fence_char = fence[0]
        fence_len = len(fence)

        # CommonMark 4.5: backtick fence info strings cannot contain backticks.
        # This prevents inline triple-backtick spans (e.g. ```foo```) from opening a fence.
        if fence_char == "`" and "`" in info_string:
            i += 1
            continue

        # Find matching closing fence (even for non-matching languages so we skip their bodies).
        j = i + 1
        while j < total and not _is_closing_fence(lines[j], fence_char, fence_len):
            j += 1

        if j >= total:
            # Unclosed fence; treat rest of document as literal.
            break

        lang_token = info_string.split(maxsplit=1)[0].lower() if info_string else ""
        if lang_token in allowed:
            block_index += 1
            body_lines = [_strip_leading_indent(line, opening_indent) for line in lines[i + 1 : j]]
            source = "\n".join(body_lines)
            results.append(
                _ParsedFence(
                    block=MarkdownBlock(
                        index=block_index,
                        kind=_block_kind_for_language(lang_token),
                        language=lang_token,
                        info_string=info_string,
                        start_line=i + 1,
                        end_line=j + 1,
                        source=source,
                    ),
                    start_idx=i,
                    end_idx=j,
                )
            )

        i = j + 1

    return results


def extract_svgbob_blocks(
    markdown_text: str,
    languages: tuple[str, ...] | list[str] | None = None,
    include_latex: bool = True,
) -> list[MarkdownBlock]:
    """Extract all fenced svgbob (and optionally LaTeX math) code blocks from Markdown text."""
    _validate_markdown_size(markdown_text)
    langs = _normalize_languages(languages, include_latex=include_latex)
    lines, _, _ = _split_lines_preserving_unicode(markdown_text)
    return [parsed.block for parsed in _parse_fences(lines, langs)]


def _find_existing_marker_span(lines: list[str], after_idx: int) -> tuple[int, int] | None:
    """If a marker-wrapped rendered block immediately follows ``after_idx``, return its span."""
    cursor = after_idx + 1
    while cursor < len(lines) and lines[cursor].strip() == "":
        cursor += 1

    if cursor >= len(lines) or lines[cursor].strip() != RENDERED_START:
        return None

    end_cursor = cursor + 1
    while end_cursor < len(lines):
        if lines[end_cursor].strip() == RENDERED_END:
            return (after_idx + 1, end_cursor)
        end_cursor += 1

    return None


def _format_rendered_output(
    svg: str,
    index: int,
    output_mode: OutputMode,
    assets_dir: Path | None,
    file_stem: str,
    relative_base: Path | None,
) -> tuple[str, str | None, tuple[Path, str] | None]:
    if output_mode == "inline_svg":
        safe_svg = _sanitize_svg_for_markdown(svg)
        return safe_svg, None, None

    if output_mode == "data_uri":
        encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
        return f"![svgbob diagram {index}](data:image/svg+xml;base64,{encoded})", None, None

    # output_mode == "svg_file"
    if assets_dir is None:
        raise ValueError("assets_dir is required when output_mode is 'svg_file'.")

    safe_stem = _validate_file_stem(file_stem)
    svg_file = assets_dir / f"{safe_stem}_{index}.svg"
    if not svg_file.resolve().is_relative_to(assets_dir.resolve()):
        raise ValueError("Resolved SVG asset path escapes assets_dir.")
    if relative_base is not None:
        try:
            rel = os.path.relpath(svg_file, start=relative_base)
            link = Path(rel).as_posix()
        except ValueError:
            # Windows cross-drive fallback
            link = svg_file.as_posix()
    else:
        link = svg_file.as_posix()

    formatted_link = _format_markdown_link_dest(link)
    return f"![svgbob diagram {index}]({formatted_link})", str(svg_file), (svg_file, svg + "\n")


def render_markdown(
    markdown_text: str,
    output_mode: OutputMode = "inline_svg",
    keep_source: bool = False,
    assets_dir: Path | None = None,
    file_stem: str = "diagram",
    relative_base: Path | None = None,
    options: RenderOptions | None = None,
    languages: tuple[str, ...] | list[str] | None = None,
    dry_run: bool = False,
    include_latex: bool = True,
) -> RenderMarkdownResult:
    """Render all fenced svgbob blocks in Markdown text.

    When ``keep_source=True``, the original code block is preserved and the
    rendered output is inserted immediately below inside idempotent HTML comment
    markers (``<!-- svgbob-mcp:start -->`` / ``<!-- svgbob-mcp:end -->``).
    When switching back to ``keep_source=False``, any adjacent marker block is
    cleaned up so duplicate SVGs are not left behind.
    """
    if output_mode == "svg_file" and assets_dir is None:
        raise ValueError("assets_dir is required when output_mode is 'svg_file'.")
    if output_mode == "svg_file":
        _validate_file_stem(file_stem)

    _validate_markdown_size(markdown_text)
    langs = _normalize_languages(languages, include_latex=include_latex)
    lines, line_ending, had_trailing_newline = _split_lines_preserving_unicode(markdown_text)
    fences = _parse_fences(lines, langs)

    if not fences:
        return RenderMarkdownResult(
            markdown=markdown_text,
            blocks_found=0,
            blocks_rendered=0,
            output_mode=output_mode,
            keep_source=keep_source,
            written_path=None,
            dry_run=dry_run,
            blocks=[],
        )

    if len(fences) > MAX_BLOCKS_PER_DOC:
        raise ValueError(
            f"Document contains {len(fences)} svgbob blocks, "
            f"exceeding limit of {MAX_BLOCKS_PER_DOC}."
        )

    has_svgbob = any(p.block.kind == "svgbob" for p in fences)
    binary_path = find_svgbob_binary() if has_svgbob else None
    deadline = time.monotonic() + MAX_DOCUMENT_RENDER_SECONDS
    out_lines: list[str] = []
    rendered_infos: list[RenderedBlockInfo] = []
    pending_writes: list[tuple[Path, str]] = []
    cursor = 0

    for parsed in fences:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(
                f"Document rendering exceeded total deadline of {MAX_DOCUMENT_RENDER_SECONDS}s."
            )
        block = parsed.block
        out_lines.extend(lines[cursor : parsed.start_idx])

        if block.kind == "latex":
            svg = render_latex_to_svg(
                block.source,
                display=True,
                color=options.stroke_color if options else None,
                background=options.background if options else None,
                font_size=options.font_size if options else None,
            )
        else:
            svg, _ = render_ascii_to_svg(
                block.source,
                options=options,
                timeout_seconds=min(DEFAULT_BLOCK_TIMEOUT_SECONDS, remaining),
                binary_path=binary_path,
                render_latex=include_latex,
            )
        rendered_md, svg_path, pending_write = _format_rendered_output(
            svg=svg,
            index=block.index,
            output_mode=output_mode,
            assets_dir=assets_dir,
            file_stem=file_stem,
            relative_base=relative_base,
        )
        if pending_write is not None:
            pending_writes.append(pending_write)

        existing = _find_existing_marker_span(lines, parsed.end_idx)

        if keep_source:
            out_lines.extend(lines[parsed.start_idx : parsed.end_idx + 1])
            out_lines.append("")
            out_lines.append(RENDERED_START)
            out_lines.extend(rendered_md.splitlines())
            out_lines.append(RENDERED_END)
        else:
            out_lines.extend(rendered_md.splitlines())

        cursor = existing[1] + 1 if existing is not None else parsed.end_idx + 1

        rendered_infos.append(
            RenderedBlockInfo(
                index=block.index,
                kind=block.kind,
                language=block.language,
                start_line=block.start_line,
                end_line=block.end_line,
                output_mode=output_mode,
                svg_path=svg_path,
                svg_bytes=len(svg.encode("utf-8")),
            )
        )

    out_lines.extend(lines[cursor:])

    # Write SVG asset files atomically only after every block rendered successfully.
    if not dry_run and pending_writes:
        if assets_dir is not None:
            assets_dir.mkdir(parents=True, exist_ok=True)
        for target_svg, content in pending_writes:
            _atomic_write_text(target_svg, content)

    result_text = line_ending.join(out_lines)
    if had_trailing_newline:
        result_text += line_ending

    return RenderMarkdownResult(
        markdown=result_text,
        blocks_found=len(fences),
        blocks_rendered=len(rendered_infos),
        output_mode=output_mode,
        keep_source=keep_source,
        written_path=None,
        dry_run=dry_run,
        blocks=rendered_infos,
    )


def render_markdown_file_on_disk(
    file_path: str | Path,
    output_path: str | Path | None = None,
    output_mode: OutputMode = "inline_svg",
    assets_dir: str | Path | None = None,
    keep_source: bool = False,
    dry_run: bool = False,
    options: RenderOptions | None = None,
    languages: tuple[str, ...] | list[str] | None = None,
    allowed_root: Path | None = None,
    include_latex: bool = True,
) -> RenderMarkdownResult:
    """Read a Markdown file, render its svgbob blocks, and optionally write output."""
    input_path = resolve_safe_path(file_path, allowed_root)
    if not input_path.is_file():
        raise FileNotFoundError(f"Markdown file not found: {input_path}")

    target_path = resolve_safe_path(output_path, allowed_root) if output_path else input_path
    resolved_assets_dir: Path | None = None
    if output_mode == "svg_file":
        if assets_dir:
            resolved_assets_dir = resolve_safe_path(assets_dir, allowed_root)
        else:
            resolved_assets_dir = resolve_safe_path(
                target_path.parent / "assets" / "svgbob",
                allowed_root,
            )

    markdown_text = read_markdown_file_safe(input_path)
    result = render_markdown(
        markdown_text=markdown_text,
        output_mode=output_mode,
        keep_source=keep_source,
        assets_dir=resolved_assets_dir,
        file_stem=target_path.stem,
        relative_base=target_path.parent,
        options=options,
        languages=languages,
        dry_run=dry_run,
        include_latex=include_latex,
    )

    written_path: str | None = None
    should_skip_noop = result.blocks_found == 0 and target_path == input_path
    if not dry_run and not should_skip_noop:
        _atomic_write_text(target_path, result.markdown)
        written_path = str(target_path)

    return result.model_copy(update={"written_path": written_path, "dry_run": dry_run})
