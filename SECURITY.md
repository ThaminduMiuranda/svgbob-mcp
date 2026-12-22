# Security Policy

## Reporting a Vulnerability

Please report security issues privately by opening a GitHub Security Advisory on this repository rather than filing a public issue.

## Deployment Hardening

`svgbob-mcp` executes the local `svgbob` CLI binary and optionally reads/writes Markdown files on disk.

- **Remote HTTP deployments:** Always run with `--remote --stateless --json-response` behind an authenticating proxy (such as Cloudflare Access). `--remote` disables `render_markdown_file`, rejects `file_path` in `list_markdown_blocks`, and redacts host binary paths.
- **Local stdio or workspace HTTP deployments:** Use `--allowed-root /path/to/workspace` (or `SVGBOB_ALLOWED_ROOT`) to confine file tools to a single directory.
- **DNS rebinding protection:** When tunneling to `127.0.0.1` via `cloudflared`, pass `--allowed-host <your-public-hostname>` instead of disabling host validation.
- **SVG/CSS injection:** `RenderOptions` validates color and font strings with strict allowlists before passing them to `svgbob`.
