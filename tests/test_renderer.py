"""Tests for the svgbob CLI wrapper and RenderOptions validation."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from svgbob_mcp.cli import build_parser, build_transport_security
from svgbob_mcp.models import RenderOptions
from svgbob_mcp.renderer import (
    MAX_DIAGRAM_CHARS,
    SvgbobNotFoundError,
    SvgbobRenderError,
    build_cli_args,
    find_svgbob_binary,
    get_svgbob_version,
    render_ascii_to_svg,
)


def test_build_cli_args_maps_verified_flags() -> None:
    opts = RenderOptions(
        background="transparent",
        fill_color="#111111",
        font_family="monospace",
        font_size=16,
        scale=1.5,
        stroke_color="rgb(10, 20, 30)",
        stroke_width=2.5,
    )
    args = build_cli_args("/usr/local/bin/svgbob", opts)
    assert args == [
        "/usr/local/bin/svgbob",
        "--background",
        "transparent",
        "--fill-color",
        "#111111",
        "--font-family",
        "monospace",
        "--font-size",
        "16",
        "--scale",
        "1.5",
        "--stroke-color",
        "rgb(10, 20, 30)",
        "--stroke-width",
        "2.5",
    ]


@pytest.mark.parametrize(
    "payload",
    [
        "white;}</style><script>alert(1)</script><style>",
        "red; background: url(evil)",
        "--output=/tmp/evil",
        "white\nblack",
        "red' onclick='alert(1)",
        "#12345",
        "#1234567",
        "rgb(///)",
        "rgba(,,,,)",
        "rgb(10,\n20,\n30)",
    ],
)
def test_render_options_rejects_css_xss_and_flag_injection(payload: str) -> None:
    with pytest.raises(ValidationError):
        RenderOptions(background=payload)
    with pytest.raises(ValidationError):
        RenderOptions(fill_color=payload)
    with pytest.raises(ValidationError):
        RenderOptions(stroke_color=payload)


@pytest.mark.parametrize(
    "font_payload",
    [
        "arial;}</style><script>alert(1)</script>",
        "-font",
        "arial'bad",
        "arial\nmono",
    ],
)
def test_render_options_rejects_unsafe_font_family(font_payload: str) -> None:
    with pytest.raises(ValidationError):
        RenderOptions(font_family=font_payload)


def test_render_options_numeric_bounds() -> None:
    with pytest.raises(ValidationError):
        RenderOptions(font_size=2)
    with pytest.raises(ValidationError):
        RenderOptions(font_size=999)
    with pytest.raises(ValidationError):
        RenderOptions(scale=float("inf"))
    with pytest.raises(ValidationError):
        RenderOptions(scale=float("nan"))
    with pytest.raises(ValidationError):
        RenderOptions(stroke_width=100.0)


def test_find_svgbob_binary_and_version() -> None:
    binary = find_svgbob_binary()
    version = get_svgbob_version(binary)
    assert version is not None
    assert "svgbob" in version.lower()


def test_missing_binary_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SVGBOB_BIN", raising=False)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(SvgbobNotFoundError):
        find_svgbob_binary()


def test_invalid_env_bin_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SVGBOB_BIN", "/nonexistent/path/to/svgbob")
    with pytest.raises(SvgbobNotFoundError):
        find_svgbob_binary()

    non_exec = tmp_path / "fake_svgbob"
    non_exec.write_text("not executable", encoding="utf-8")
    non_exec.chmod(0o644)
    monkeypatch.setenv("SVGBOB_BIN", str(non_exec))
    with pytest.raises(SvgbobNotFoundError):
        find_svgbob_binary()


def test_render_ascii_to_svg_real_and_unicode() -> None:
    diagram = "┌───┐\n│ A │\n└───┘\n"
    svg, binary = render_ascii_to_svg(diagram)
    assert binary
    assert svg.startswith("<svg")
    assert "</svg>" in svg
    assert "A" in svg


def test_render_ascii_to_svg_with_options() -> None:
    diagram = "+---+\n| B |\n+---+\n"
    opts = RenderOptions(font_size=18, stroke_color="navy", background="transparent")
    svg, _ = render_ascii_to_svg(diagram, options=opts)
    assert "navy" in svg
    assert "18" in svg


def test_render_ascii_to_svg_size_limit() -> None:
    with pytest.raises(SvgbobRenderError, match="maximum allowed size"):
        render_ascii_to_svg("a" * (MAX_DIAGRAM_CHARS + 1))


def test_render_ascii_to_svg_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    def _timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="svgbob", timeout=1)

    monkeypatch.setattr(subprocess, "run", _timeout)
    with pytest.raises(SvgbobRenderError, match="timed out"):
        render_ascii_to_svg("+---+\n", binary_path="/usr/bin/true")

    def _nonzero(*args, **kwargs):
        return subprocess.CompletedProcess(args=["svgbob"], returncode=2, stdout="", stderr="boom")

    monkeypatch.setattr(subprocess, "run", _nonzero)
    with pytest.raises(SvgbobRenderError, match="boom"):
        render_ascii_to_svg("+---+\n", binary_path="/usr/bin/true")

    def _not_svg(*args, **kwargs):
        return subprocess.CompletedProcess(args=["svgbob"], returncode=0, stdout="hello", stderr="")

    monkeypatch.setattr(subprocess, "run", _not_svg)
    with pytest.raises(SvgbobRenderError, match="valid SVG"):
        render_ascii_to_svg("+---+\n", binary_path="/usr/bin/true")


def test_cli_parser_remote_flags() -> None:
    parser = build_parser()
    args = parser.parse_args(
        [
            "--transport",
            "streamable-http",
            "--stateless",
            "--json-response",
            "--remote",
            "--allowed-root",
            "/tmp/docs",
            "--allowed-host",
            "svgbob.example.com",
            "--allowed-origin",
            "https://mcp.example.com",
        ]
    )
    assert args.transport == "streamable-http"
    assert args.stateless is True
    assert args.json_response is True
    assert args.remote is True
    assert args.allowed_root == "/tmp/docs"
    assert args.allowed_hosts == ["svgbob.example.com"]
    assert args.allowed_origins == ["https://mcp.example.com"]

    ts = build_transport_security(args.allowed_hosts, args.allowed_origins)
    assert ts is not None
    assert ts.enable_dns_rebinding_protection is True
    assert "svgbob.example.com" in ts.allowed_hosts
    assert "127.0.0.1:*" in ts.allowed_hosts
    assert "https://mcp.example.com" in ts.allowed_origins
