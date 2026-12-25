# svgbob-mcp

An open-source Model Context Protocol (MCP) server that renders ASCII and Unicode diagrams into crisp SVG graphics inside Markdown files using [ivanceras/svgbob](https://github.com/ivanceras/svgbob).

Built with `uv` and the official [MCP Python SDK v2](https://github.com/modelcontextprotocol/python-sdk), with first-class support for **Cloudflare Code Mode** (`@cloudflare/codemode` and Cloudflare Access MCP Portal) and an optional zero-dependency **Cloudflare Worker (`svgbob-wasm`)** deployment under [`worker/`](worker/).

## Architecture

![svgbob-mcp architecture](docs/architecture.svg)

<details>
<summary>View ASCII source (rendered via svgbob-mcp on Cloudflare MCP Portal)</summary>

```svgbob
.---------------------------------------.
|              MCP Clients              |
|  Claude   -   Cursor   -  Antigravity |
'---------------------------------------'
          |                   |
       stdio uv             HTTPS
          v                   v
+------------------+  +------------------+
|  Local Python    |  | Cloudflare       |
|  svgbob-mcp      |  | MCP Portal       |
|  MCP SDK v2      |  | Code Mode        |
+------------------+  +------------------+
          |                   |
      subprocess           Bearer
          v                   v
+------------------+  +------------------+
|   svgbob CLI     |  | Cloudflare       |
|   Rust 0.7.6     |  | Worker + WASM    |
+------------------+  +------------------+
          |                   |
          v                   v
.------------------.  .------------------.
| Local .md files  |  | SVG / Markdown   |
| inline,file,uri  |  | inline, data_uri |
'------------------'  '------------------'
```

</details>

## Features

- Render standalone ASCII/Unicode diagrams to SVG (`render_svg`)
- Render standalone LaTeX math expressions to SVG (`render_latex_svg`) using `ziamath` (Python, zero TeX Live) or `mathjax-full` (Cloudflare Worker, zero DOM)
- Render inline `$...$` LaTeX math labels directly inside `svgbob` ASCII boxes and arrows (box alignment preserved)
- List fenced `svgbob` / `bob` / `latex` / `tex` / `math` code blocks in Markdown text or files (`list_markdown_blocks`)
- Transform Markdown documents with three embedding modes:
  - `inline_svg` - embed CommonMark-safe `<svg>...</svg>` directly (blank lines inside `<style>` are stripped so GFM/GitHub/VS Code render properly)
  - `svg_file` - write `.svg` files atomically after all blocks render and insert properly escaped relative Markdown links
  - `data_uri` - embed base64 `data:image/svg+xml;base64,...` images
- Idempotent `keep_source=true` mode using `<!-- svgbob-mcp:start -->` and `<!-- svgbob-mcp:end -->` markers (and automatic cleanup when switching back to `keep_source=false`)
- Safe `dry_run=true` preview mode for file operations
- Strict input validation on `RenderOptions` to prevent SVG/CSS injection
- Dual transport support: `stdio` and `streamable-http` (`/mcp`) with `--stateless`, `--json-response`, `--remote`, `--allowed-root`, `--allowed-host`, and `/health`
- Cloudflare Code Mode ready: JS-identifier-safe tool names, strict Pydantic input/output schemas with parameter descriptions, actionable `ToolError` messages, and `structuredContent` JSON

## Prerequisites

1. **Install `svgbob`:**
   - macOS / Linux (Homebrew):
     ```bash
     brew install svgbob
     ```
   - Cross-platform (Cargo / Rust):
     ```bash
     cargo install svgbob_cli --version 0.7.6 --locked
     ```
   - Or point to a custom binary with `SVGBOB_BIN=/path/to/svgbob`.

2. **Install `uv`:**
   - https://docs.astral.sh/uv/

## Quickstart

Run locally over `stdio`:

```bash
uv sync --dev
uv run svgbob-mcp
```

Or run via module:

```bash
uv run python -m svgbob_mcp
```

Or run over Streamable HTTP in safe remote mode (recommended for Cloudflare Tunnel / MCP Portal):

```bash
uv run svgbob-mcp \
  --transport streamable-http \
  --host 127.0.0.1 \
  --port 8000 \
  --stateless \
  --json-response \
  --remote \
  --allowed-host svgbob.example.com
```

The MCP endpoint is served at `http://127.0.0.1:8000/mcp` and a health check is available at `http://127.0.0.1:8000/health`.

## Client Configuration

### Claude Desktop / Cursor / Claude Code (stdio)

```json
{
  "mcpServers": {
    "svgbob": {
      "command": "uv",
      "args": ["--directory", "/path/to/svgbob_mcp", "run", "svgbob-mcp"]
    }
  }
}
```

To confine local file tools to a single directory, pass `--allowed-root /path/to/workspace` (or set `SVGBOB_ALLOWED_ROOT`).

### Remote Streamable HTTP

```json
{
  "mcpServers": {
    "svgbob": {
      "type": "http",
      "url": "https://svgbob.example.com/mcp"
    }
  }
}
```

## Cloudflare Code Mode Support

`svgbob-mcp` is designed for [`@cloudflare/codemode`](https://developers.cloudflare.com/agents/tools/codemode/) and Cloudflare Access MCP Portal:

- Every tool name is a short, valid JavaScript identifier
- Every tool defines strict Pydantic input and output models with parameter descriptions for TypeScript code generation
- Every tool returns typed `structuredContent` JSON so Code Mode scripts read fields directly
- Expected errors raise MCP `ToolError` so callers receive actionable error text
- `--stateless --json-response --remote --allowed-host <host>` avoids session affinity issues, proxy SSE buffering, filesystem exposure, and DNS rebinding `421` errors behind Cloudflare Tunnel

See [`examples/cloudflare-codemode/agent.ts`](examples/cloudflare-codemode/agent.ts) for an integration example.

## Cloudflare Workers Deployment (`worker/`)

For always-on serverless hosting on the **Cloudflare Free plan** (\$0/month, no local daemon or `cloudflared` tunnel needed), see [`worker/`](worker/):

- **Runtime:** Zero-runtime-dependency ES module using raw `svgbob_wasm_bg.wasm` from `svgbob-wasm@1.0.0` (0 imports)
- **Bundle & startup:** `475 KiB` raw / `158 KiB` gzipped (<1% of the 64 MiB Workers bundle limit), ~`4 ms` startup, <`1 ms` render for typical diagrams
- **Endpoints:** `GET /health` (unauthenticated) and `POST /mcp` (constant-time Bearer auth via `MCP_AUTH_TOKEN` secret)
- **Remote tools exposed:** `render_svg`, `render_latex_svg`, `list_markdown_blocks`, `render_markdown_text`, `check_svgbob_env` (input capped at 6,000 diagram chars, 2,000 LaTeX chars, and 10 blocks/doc)

### GitHub Actions Auto-Deploy

On push to `main`, `.github/workflows/ci.yml` runs Python tests, Worker tests, and automatically deploys `worker/` via `cf deploy` when these repository secrets are configured:

- `CLOUDFLARE_API_TOKEN` - API token with Workers Scripts Write
- `CLOUDFLARE_ACCOUNT_ID` - your Cloudflare account ID
- `SVGBOB_MCP_DOMAIN` - custom domain hostname for the Worker
- `MCP_AUTH_TOKEN` - (optional) Bearer auth token secret; omit to keep the existing Worker secret untouched

If those secrets are not set (e.g. on forks), the deploy step skips cleanly.

Deploy with the official `cf` CLI:

```bash
cd worker
cf deploy --secrets-file /path/to/svgbob-mcp.env
```

### Attaching to a Cloudflare Access MCP Portal

1. Register the remote MCP server (`POST /accounts/{id}/access/ai-controls/mcp/servers`) with `auth_type: "bearer"`.
2. Attach it to your portal (`PUT /accounts/{id}/access/ai-controls/mcp/portals/{portal_id}`) while preserving any existing servers in the `servers` array.
3. Trigger capability sync (`POST /accounts/{id}/access/ai-controls/mcp/servers/{server_id}/sync`).
4. **Important:** Create a Cloudflare Access Application of `type: "mcp"` targeting `{ "type": "via_mcp_server_portal", "mcp_server_id": "<server_id>" }` with your allow/service-token policies. Without this Access Application, the portal will keep the server synced in the API but will not expose its tools to clients.

## Tools Reference

| Tool | Purpose | Available in `--remote` | Writes Disk |
| :--- | :--- | :--- | :--- |
| `render_svg` | Render a single ASCII/Unicode diagram string (with optional inline `$...$` LaTeX labels) to SVG | Yes | No |
| `render_latex_svg` | Render a standalone LaTeX math expression to SVG | Yes | No |
| `list_markdown_blocks` | List fenced `svgbob` / `bob` / `latex` / `tex` / `math` blocks in text or a file | Text only | No |
| `render_markdown_text` | Render blocks in a Markdown string (`inline_svg` or `data_uri`) | Yes | No |
| `render_markdown_file` | Render blocks in a Markdown file (`inline_svg`, `svg_file`, `data_uri`) | No | Optional (`dry_run`) |
| `check_svgbob_env` | Check whether `svgbob` is installed and report its version | Yes (path redacted) | No |

### Supported Styling Options (`options`)

All flags map directly to verified `svgbob` 0.7.x CLI options and are validated against strict allowlists:

- `background` - CSS named color, hex, or `rgb/rgba/hsl/hsla(...)` (default: `'white'`)
- `fill_color` - CSS named color, hex, or `rgb/rgba/hsl/hsla(...)` (default: `'black'`)
- `font_family` - safe font family characters starting with alphanumeric (default: `'arial'`)
- `font_size` - integer font size in pixels, range `4` to `200` (default: `14`)
- `scale` - positive finite scale factor, max `20` (default: `1`)
- `stroke_color` - CSS named color, hex, or `rgb/rgba/hsl/hsla(...)` (default: `'black'`)
- `stroke_width` - positive finite stroke width, max `50` (default: `2`)

## Development

```bash
uv sync --dev
uv run ruff format --check .
uv run ruff check .
uv run pytest -v
uv build
```

## Security

See [SECURITY.md](SECURITY.md) for deployment guidance and vulnerability reporting.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT - see [LICENSE](LICENSE).
