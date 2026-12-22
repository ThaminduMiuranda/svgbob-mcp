# svgbob-mcp Cloudflare Worker

Zero-runtime-dependency, stateless Cloudflare Worker MCP server powered by `svgbob-wasm@1.0.0` (`svgbob_wasm_bg.wasm`, 458,045 bytes, zero WASM imports).

## Files

- `src/worker.js` — Single-file ES module implementing `GET /health` and stateless JSON-RPC 2.0 `POST /mcp` using Web Standard APIs only.
- `src/svgbob_wasm_bg.wasm` — Raw WASM binary extracted from `svgbob-wasm@1.0.0` (Apache-2.0).
- `test_worker.mjs` — Node test suite covering WASM rendering, option validation/XSS blocking, fence parsing, CommonMark blank-line stripping, idempotent markers, Bearer auth, and MCP JSON-RPC endpoints.

## Endpoints

- `GET /health` (unauthenticated):
  ```json
  { "status": "ok", "runtime": "cloudflare-workers-wasm", "version": "0.1.0" }
  ```
- `POST /mcp` (requires `Authorization: Bearer <MCP_AUTH_TOKEN>` when `MCP_AUTH_TOKEN` is bound):
  - `initialize` (`protocolVersion: "2025-03-26"`)
  - `notifications/*` (202 Accepted)
  - `ping`
  - `tools/list` (`render_svg`, `list_markdown_blocks`, `render_markdown_text`, `check_svgbob_env`)
  - `tools/call` (returns both `content` text JSON and `structuredContent`; `isError: true` on validation/render errors)

## Local Tests

```bash
node worker/test_worker.mjs
```

## Deployment (Multipart Upload)

Deploy via Cloudflare Workers REST API multipart upload with:
- `main_module`: `worker.js` (from `src/worker.js`)
- `svgbob_wasm_bg.wasm` (`application/wasm` module from `src/svgbob_wasm_bg.wasm`)
- Secret binding: `MCP_AUTH_TOKEN` (`secret_text`)
