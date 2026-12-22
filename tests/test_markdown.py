"""Tests for Markdown block extraction, CommonMark edge cases, and rendering."""

from __future__ import annotations

from pathlib import Path

import pytest

from svgbob_mcp.markdown import (
    MAX_MARKDOWN_BYTES,
    RENDERED_END,
    RENDERED_START,
    extract_svgbob_blocks,
    read_markdown_file_safe,
    render_markdown,
    render_markdown_file_on_disk,
    resolve_safe_path,
)

SAMPLE_MD = """# Heading

```python
print("leave me alone")
```

```svgbob title="box"
+---+
| X |
+---+
```

~~~BOB
.---.
| Y |
'---'
~~~
"""


def test_extract_svgbob_blocks_handles_backticks_and_tildes() -> None:
    blocks = extract_svgbob_blocks(SAMPLE_MD)
    assert len(blocks) == 2
    assert blocks[0].index == 1
    assert blocks[0].language == "svgbob"
    assert blocks[0].info_string == 'svgbob title="box"'
    assert blocks[0].start_line == 7
    assert blocks[0].end_line == 11
    assert "| X |" in blocks[0].source

    assert blocks[1].index == 2
    assert blocks[1].language == "bob"
    assert blocks[1].start_line == 13
    assert blocks[1].end_line == 17
    assert "| Y |" in blocks[1].source


def test_inline_triple_backticks_do_not_break_fence_parsing() -> None:
    md = "```foo``` inline code\n\n```svgbob\n+---+\n| A |\n+---+\n```\n"
    blocks = extract_svgbob_blocks(md)
    assert len(blocks) == 1
    assert blocks[0].source == "+---+\n| A |\n+---+"


def test_tab_indented_fence_is_ignored() -> None:
    md = "\t```svgbob\n\t+---+\n\t```\n"
    assert extract_svgbob_blocks(md) == []


def test_nested_four_backtick_fence_and_indented_body() -> None:
    md = (
        "````markdown\n"
        "```svgbob\n"
        "+---+\n"
        "```\n"
        "````\n\n"
        "  ```svgbob\n"
        "  +---+\n"
        "  | I |\n"
        "  +---+\n"
        "  ```\n"
    )
    blocks = extract_svgbob_blocks(md)
    assert len(blocks) == 1
    assert blocks[0].source == "+---+\n| I |\n+---+"


def test_unclosed_fence_is_ignored() -> None:
    md = "```svgbob\n+---+\n| U |\n"
    assert extract_svgbob_blocks(md) == []


def test_blank_languages_raises() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        extract_svgbob_blocks(SAMPLE_MD, languages=["  "])


def test_render_markdown_inline_svg_has_no_blank_lines() -> None:
    result = render_markdown(SAMPLE_MD, output_mode="inline_svg")
    assert result.blocks_found == 2
    assert result.blocks_rendered == 2
    assert "<svg" in result.markdown
    assert 'print("leave me alone")' in result.markdown
    assert "```svgbob" not in result.markdown
    assert "~~~BOB" not in result.markdown

    # Ensure no blank line exists inside any <svg>...</svg> block (CommonMark HTML block rule)
    svg_chunks = result.markdown.split("<svg")[1:]
    assert len(svg_chunks) == 2
    for chunk in svg_chunks:
        body = chunk.split("</svg>", maxsplit=1)[0]
        assert "\n\n" not in body


def test_render_markdown_preserves_crlf() -> None:
    crlf_md = "```svgbob\r\n+---+\r\n| C |\r\n+---+\r\n```\r\n"
    result = render_markdown(crlf_md, output_mode="inline_svg")
    assert "\r\n" in result.markdown
    assert "<svg" in result.markdown


def test_render_markdown_data_uri() -> None:
    result = render_markdown(SAMPLE_MD, output_mode="data_uri")
    assert result.blocks_rendered == 2
    assert "data:image/svg+xml;base64," in result.markdown
    assert "![svgbob diagram 1]" in result.markdown
    assert "![svgbob diagram 2]" in result.markdown


def test_render_markdown_keep_source_idempotent_and_cleanup() -> None:
    first = render_markdown(SAMPLE_MD, output_mode="inline_svg", keep_source=True)
    assert RENDERED_START in first.markdown
    assert RENDERED_END in first.markdown
    assert "```svgbob" in first.markdown
    assert "~~~BOB" in first.markdown

    second = render_markdown(first.markdown, output_mode="inline_svg", keep_source=True)
    assert second.markdown == first.markdown
    assert second.markdown.count(RENDERED_START) == 2
    assert second.markdown.count(RENDERED_END) == 2

    # Switching back to keep_source=False removes orphan markers and duplicate SVGs.
    collapsed = render_markdown(second.markdown, output_mode="inline_svg", keep_source=False)
    assert RENDERED_START not in collapsed.markdown
    assert RENDERED_END not in collapsed.markdown
    assert collapsed.markdown.count("<svg") == 2


def test_render_markdown_file_svg_file_mode_and_escaped_links(tmp_path: Path) -> None:
    md_file = tmp_path / "My Doc (v1).md"
    md_file.write_text(SAMPLE_MD, encoding="utf-8")

    result = render_markdown_file_on_disk(
        file_path=md_file,
        output_mode="svg_file",
        keep_source=False,
        dry_run=False,
    )
    assert result.written_path == str(md_file.resolve())
    assert result.blocks_rendered == 2

    svg1 = tmp_path / "assets" / "svgbob" / "My Doc (v1)_1.svg"
    svg2 = tmp_path / "assets" / "svgbob" / "My Doc (v1)_2.svg"
    assert svg1.is_file()
    assert svg2.is_file()
    assert "<svg" in svg1.read_text(encoding="utf-8")
    assert "(assets/svgbob/My%20Doc%20%28v1%29_1.svg)" in md_file.read_text(encoding="utf-8")


def test_render_markdown_file_noop_skips_write(tmp_path: Path) -> None:
    md_file = tmp_path / "plain.md"
    md_file.write_text("# No diagrams here\n", encoding="utf-8")

    result = render_markdown_file_on_disk(file_path=md_file)
    assert result.blocks_found == 0
    assert result.written_path is None


def test_render_markdown_file_dry_run_skips_writes(tmp_path: Path) -> None:
    md_file = tmp_path / "doc.md"
    md_file.write_text(SAMPLE_MD, encoding="utf-8")

    result = render_markdown_file_on_disk(
        file_path=md_file,
        output_mode="svg_file",
        dry_run=True,
    )
    assert result.dry_run is True
    assert result.written_path is None
    assert md_file.read_text(encoding="utf-8") == SAMPLE_MD
    assert not (tmp_path / "assets").exists()


def test_allowed_root_blocks_escape(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "secret.md"
    outside.write_text("# secret\n", encoding="utf-8")

    with pytest.raises(PermissionError, match="outside allowed root"):
        resolve_safe_path(outside, root)

    with pytest.raises(PermissionError, match="outside allowed root"):
        render_markdown_file_on_disk(file_path=outside, allowed_root=root)


def test_file_stem_injection_and_traversal_rejected(tmp_path: Path) -> None:
    assets_dir = tmp_path / "assets"
    md = "```svgbob\n+-+\n|A|\n+-+\n```\n"
    for bad_stem in (
        "a><script>alert(1)</script><!-- svgbob-mcp:end -->",
        "../escape",
        "sub/dir",
        "",
    ):
        with pytest.raises(ValueError, match="Invalid file_stem"):
            render_markdown(md, output_mode="svg_file", assets_dir=assets_dir, file_stem=bad_stem)


def test_max_markdown_bytes_enforced(tmp_path: Path) -> None:
    oversized = "a" * (MAX_MARKDOWN_BYTES + 1)
    with pytest.raises(ValueError, match="maximum allowed size"):
        extract_svgbob_blocks(oversized)
    with pytest.raises(ValueError, match="maximum allowed size"):
        render_markdown(oversized)

    big_file = tmp_path / "big.md"
    big_file.write_bytes(b"a" * (MAX_MARKDOWN_BYTES + 1))
    with pytest.raises(ValueError, match="maximum allowed size"):
        read_markdown_file_safe(big_file)


def test_read_markdown_file_safe_blocks_symlink(tmp_path: Path) -> None:
    target = tmp_path / "real.md"
    target.write_text("# hi\n", encoding="utf-8")
    link = tmp_path / "link.md"
    link.symlink_to(target)
    with pytest.raises(PermissionError, match="symlink"):
        read_markdown_file_safe(link)


def test_atomic_write_leaves_no_temp_files(tmp_path: Path) -> None:
    md_file = tmp_path / "atomic.md"
    md_file.write_text(SAMPLE_MD, encoding="utf-8")
    result = render_markdown_file_on_disk(file_path=md_file, output_mode="svg_file")
    assert result.written_path == str(md_file.resolve())
    tmp_leftovers = list(tmp_path.rglob("*.tmp"))
    assert tmp_leftovers == []
