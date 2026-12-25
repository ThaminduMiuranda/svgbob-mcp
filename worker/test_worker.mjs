import assert from "node:assert/strict";
import fs from "node:fs";
import module from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const wasmPath = path.join(__dirname, "src", "svgbob_wasm_bg.wasm");

// Register a minimal synchronous loader hook so Node imports `.wasm` as WebAssembly.Module
// just like Cloudflare Workers does.
module.registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier.endsWith(".wasm")) {
      const parentDir = context.parentURL
        ? path.dirname(fileURLToPath(context.parentURL))
        : __dirname;
      const target = path.resolve(parentDir, specifier);
      return { url: pathToFileURL(target).href, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url.endsWith(".wasm")) {
      const bytes = fs.readFileSync(fileURLToPath(url));
      const source = `
        import fs from "node:fs";
        const mod = new WebAssembly.Module(fs.readFileSync(${JSON.stringify(fileURLToPath(url))}));
        export default mod;
      `;
      void bytes;
      return { format: "module", source, shortCircuit: true };
    }
    return nextLoad(url, context);
  },
});

const workerModule = await import("./src/worker.js");
const worker = workerModule.default;
const {
  validateOptions,
  applySvgOptions,
  sanitizeSvgForMarkdown,
  timingSafeEqualStr,
} = workerModule;

const AUTH_TOKEN = "test-secret-token-123";
const ENV = { MCP_AUTH_TOKEN: AUTH_TOKEN };

async function postMcp(body, { token = AUTH_TOKEN, env = ENV } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (token !== null) {
    headers.Authorization = `Bearer ${token}`;
  }
  const req = new Request("https://svgbob-mcp.example.com/mcp", {
    method: "POST",
    headers,
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
  return worker.fetch(req, env);
}

let passed = 0;
async function test(name, fn) {
  await fn();
  passed += 1;
  console.log(`  PASS: ${name}`);
}

console.log("Running svgbob-mcp Cloudflare Worker tests...");

await test("wasm binary exists and is expected size", () => {
  const stat = fs.statSync(wasmPath);
  assert.equal(stat.size, 458045);
});

await test("GET /health returns 200 ok unauthenticated", async () => {
  const res = await worker.fetch(new Request("https://svgbob-mcp.example.com/health"), ENV);
  assert.equal(res.status, 200);
  const json = await res.json();
  assert.deepEqual(json, {
    status: "ok",
    runtime: "cloudflare-workers-wasm",
    version: "0.2.0",
  });
});

await test("GET /health rejects non-GET with 405", async () => {
  const res = await worker.fetch(
    new Request("https://svgbob-mcp.example.com/health", { method: "POST" }),
    ENV,
  );
  assert.equal(res.status, 405);
});

await test("unknown path returns 404", async () => {
  const res = await worker.fetch(new Request("https://svgbob-mcp.example.com/nope"), ENV);
  assert.equal(res.status, 404);
});

await test("POST /mcp enforces bearer auth in constant time", async () => {
  assert.equal(await timingSafeEqualStr("abc", "abc"), true);
  assert.equal(await timingSafeEqualStr("abc", "abd"), false);
  assert.equal(await timingSafeEqualStr("abc", "abcd"), false);

  const unconfigured = await postMcp(
    { jsonrpc: "2.0", id: 1, method: "ping" },
    { token: AUTH_TOKEN, env: {} },
  );
  assert.equal(unconfigured.status, 503);

  const emptySecret = await postMcp(
    { jsonrpc: "2.0", id: 1, method: "ping" },
    { token: AUTH_TOKEN, env: { MCP_AUTH_TOKEN: "" } },
  );
  assert.equal(emptySecret.status, 503);

  const missing = await postMcp({ jsonrpc: "2.0", id: 1, method: "ping" }, { token: null });
  assert.equal(missing.status, 401);
  const missingBody = await missing.json();
  assert.equal(missingBody.error.code, -32001);

  const wrong = await postMcp({ jsonrpc: "2.0", id: 1, method: "ping" }, { token: "wrong" });
  assert.equal(wrong.status, 401);

  const ok = await postMcp({ jsonrpc: "2.0", id: 1, method: "ping" }, { token: AUTH_TOKEN });
  assert.equal(ok.status, 200);
  assert.equal(ok.headers.get("X-Content-Type-Options"), "nosniff");
  assert.equal(ok.headers.get("Cache-Control"), "no-store");
  assert.deepEqual((await ok.json()).result, {});
});

await test("POST /mcp rejects non-JSON Content-Type (415), oversize body (413), and invalid id (400)", async () => {
  const nonJson = await worker.fetch(
    new Request("https://svgbob-mcp.example.com/mcp", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${AUTH_TOKEN}`,
        "Content-Type": "text/plain",
      },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "ping" }),
    }),
    ENV,
  );
  assert.equal(nonJson.status, 415);

  const hugeBody = "x".repeat(256 * 1024 + 1);
  const tooLarge = await postMcp(hugeBody);
  assert.equal(tooLarge.status, 413);

  const badId = await postMcp({ jsonrpc: "2.0", id: { bad: true }, method: "ping" });
  assert.equal(badId.status, 400);
});

await test("POST /mcp rejects invalid JSON and non-POST", async () => {
  const getRes = await worker.fetch(new Request("https://svgbob-mcp.example.com/mcp"), ENV);
  assert.equal(getRes.status, 405);

  const badJson = await postMcp("{not json");
  assert.equal(badJson.status, 400);
  assert.equal((await badJson.json()).error.code, -32700);
});

await test("initialize and notifications/initialized", async () => {
  const initRes = await postMcp({
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: { name: "t", version: "1" } },
  });
  assert.equal(initRes.status, 200);
  const initJson = await initRes.json();
  assert.equal(initJson.result.protocolVersion, "2025-03-26");
  assert.equal(initJson.result.serverInfo.name, "svgbob-mcp");
  assert.ok(initJson.result.capabilities.tools);
  assert.ok(initJson.result.instructions.includes("remote mode"));

  const notifRes = await postMcp({
    jsonrpc: "2.0",
    method: "notifications/initialized",
  });
  assert.equal(notifRes.status, 202);
  assert.equal(await notifRes.text(), "");
});

await test("tools/list returns all 5 remote tools with schemas and annotations", async () => {
  const res = await postMcp({ jsonrpc: "2.0", id: 2, method: "tools/list" });
  const json = await res.json();
  const names = json.result.tools.map((t) => t.name);
  assert.deepEqual(names, [
    "render_svg",
    "list_markdown_blocks",
    "render_markdown_text",
    "render_latex_svg",
    "check_svgbob_env",
  ]);
  for (const tool of json.result.tools) {
    assert.ok(tool.inputSchema, `${tool.name} missing inputSchema`);
    assert.ok(tool.outputSchema, `${tool.name} missing outputSchema`);
    assert.equal(tool.annotations.readOnlyHint, true);
    assert.equal(tool.annotations.destructiveHint, false);
  }
});

await test("tools/call render_latex_svg renders math and blocks dangerous macros", async () => {
  const res = await postMcp({
    jsonrpc: "2.0",
    id: 201,
    method: "tools/call",
    params: {
      name: "render_latex_svg",
      arguments: {
        latex: "\\int_0^\\infty e^{-x^2}\\,dx = \\frac{\\sqrt{\\pi}}{2}",
        display: true,
        color: "#1e293b",
        background: "#ffffff",
        font_size: 20,
      },
    },
  });
  const json = await res.json();
  assert.ok(!json.result.isError);
  const sc = json.result.structuredContent;
  assert.ok(sc.svg.startsWith("<svg"));
  assert.ok(sc.svg.includes("</svg>"));
  assert.ok(sc.svg.includes("#1e293b"));
  assert.ok(sc.svg.includes('fill="#ffffff"'));
  assert.equal(sc.display, true);
  assert.equal(sc.engine, "mathjax-full");

  for (const bad of ["\\href{javascript:alert(1)}{x}", "\\require{html}", "\\style{color:red}{x}"]) {
    const badRes = await postMcp({
      jsonrpc: "2.0",
      id: 202,
      method: "tools/call",
      params: { name: "render_latex_svg", arguments: { latex: bad } },
    });
    const badJson = await badRes.json();
    assert.equal(badJson.result.isError, true, `expected error for ${bad}`);
  }
});

await test("tools/call render_svg renders inline $...$ LaTeX labels inside boxes", async () => {
  const diagram = "+-------------+\n|  $E = mc^2$ |\n+-------------+";
  const res = await postMcp({
    jsonrpc: "2.0",
    id: 203,
    method: "tools/call",
    params: { name: "render_svg", arguments: { diagram } },
  });
  const json = await res.json();
  assert.ok(!json.result.isError);
  const svg = json.result.structuredContent.svg;
  assert.equal((svg.match(/<svg\b/g) ?? []).length, 2, "expected outer + nested math <svg>");
  assert.ok(!svg.includes("ZM0M"), "placeholder token must be replaced");
});

await test("render_markdown_text renders mixed svgbob and latex blocks", async () => {
  const md = [
    "```svgbob",
    "+----------+",
    "| $x + 1$  |",
    "+----------+",
    "```",
    "",
    "```latex",
    "a^2 + b^2 = c^2",
    "```",
  ].join("\n");
  const listed = await postMcp({
    jsonrpc: "2.0",
    id: 204,
    method: "tools/call",
    params: { name: "list_markdown_blocks", arguments: { markdown_text: md } },
  });
  const listedSc = (await listed.json()).result.structuredContent;
  assert.equal(listedSc.block_count, 2);
  assert.equal(listedSc.blocks[0].kind, "svgbob");
  assert.equal(listedSc.blocks[1].kind, "latex");

  const rendered = await postMcp({
    jsonrpc: "2.0",
    id: 205,
    method: "tools/call",
    params: {
      name: "render_markdown_text",
      arguments: { markdown_text: md, output_mode: "inline_svg", keep_source: true },
    },
  });
  const sc = (await rendered.json()).result.structuredContent;
  assert.equal(sc.blocks_rendered, 2);
  assert.ok(sc.markdown.includes("```latex"));
  assert.ok((sc.markdown.match(/<!-- svgbob-mcp:start -->/g) ?? []).length === 2);
  assert.ok((sc.markdown.match(/<svg\b/g) ?? []).length >= 3);
});

await test("tools/call check_svgbob_env returns available true", async () => {
  const res = await postMcp({
    jsonrpc: "2.0",
    id: 3,
    method: "tools/call",
    params: { name: "check_svgbob_env", arguments: {} },
  });
  const json = await res.json();
  assert.equal(json.result.structuredContent.available, true);
  assert.equal(json.result.structuredContent.binary_path, null);
  assert.deepEqual(JSON.parse(json.result.content[0].text), json.result.structuredContent);
});

await test("tools/call render_svg renders diagram and applies validated options", async () => {
  const diagram = "+---+   +---+\n| A |-->| B |\n+---+   +---+";
  const res = await postMcp({
    jsonrpc: "2.0",
    id: 4,
    method: "tools/call",
    params: {
      name: "render_svg",
      arguments: {
        diagram,
        options: {
          background: "#f8fafc",
          stroke_color: "#0f172a",
          fill_color: "rgb(255, 0, 128)",
          font_family: "Fira Code, monospace",
          font_size: 16,
          stroke_width: 2.5,
          scale: 2,
        },
      },
    },
  });
  const json = await res.json();
  assert.ok(!json.result.isError);
  const sc = json.result.structuredContent;
  assert.ok(sc.svg.startsWith("<svg"));
  assert.ok(sc.svg.includes("fill:#f8fafc;"));
  assert.ok(sc.svg.includes("stroke:#0f172a;"));
  assert.ok(sc.svg.includes("fill:rgb(255, 0, 128);"));
  assert.ok(sc.svg.includes("font-family:Fira Code, monospace;"));
  assert.ok(sc.svg.includes("font-size:16px;"));
  assert.ok(sc.svg.includes("stroke-width:2.5;"));
  assert.ok(sc.svg.includes('width="224"'));
  assert.ok(sc.svg.includes('height="128"'));
  assert.ok(sc.svg.includes('viewBox="0 0 112 64"'));
  assert.equal(sc.char_count, sc.svg.length);
  assert.equal(sc.svgbob_bin, null);
  assert.deepEqual(JSON.parse(json.result.content[0].text), sc);
});

await test("validation blocks CSS/SVG XSS and out-of-bounds numbers", async () => {
  const badOptions = [
    { background: "red;}</style><script>alert(1)</script>" },
    { stroke_color: "url(javascript:alert(1))" },
    { fill_color: "red\" onload=\"alert(1)" },
    { font_family: "Arial; background: red" },
    { font_family: "-leading-dash" },
    { font_size: 3 },
    { font_size: 201 },
    { font_size: 14.5 },
    { scale: 0 },
    { scale: -1 },
    { scale: 21 },
    { stroke_width: 0 },
    { stroke_width: 51 },
    { background: "#12345" },
    { background: "#1234567" },
    { fill_color: "rgb(///)" },
    { fill_color: "rgba(,,,,)" },
    { stroke_color: "rgb(10,\n20,\n30)" },
  ];
  for (const opts of badOptions) {
    assert.throws(() => validateOptions(opts), `expected throw for ${JSON.stringify(opts)}`);
  }

  const res = await postMcp({
    jsonrpc: "2.0",
    id: 5,
    method: "tools/call",
    params: {
      name: "render_svg",
      arguments: { diagram: "+-+", options: { background: "red}</style><script>" } },
    },
  });
  const json = await res.json();
  assert.equal(json.result.isError, true);
  assert.ok(json.result.content[0].text.includes("Invalid background"));
});

await test("render_svg enforces MAX_DIAGRAM_CHARS (6,000)", async () => {
  const huge = "a".repeat(6_001);
  const res = await postMcp({
    jsonrpc: "2.0",
    id: 6,
    method: "tools/call",
    params: { name: "render_svg", arguments: { diagram: huge } },
  });
  const json = await res.json();
  assert.equal(json.result.isError, true);
  assert.ok(json.result.content[0].text.includes("6000"));
});

await test("list_markdown_blocks mirrors CommonMark fence rules", async () => {
  const md = [
    "Inline ```svgbob``` should not open a fence.",
    "\t```svgbob",
    "\t| tab-indented |",
    "\t```",
    "  ```svgbob title=demo",
    "  +---+",
    "  | A |",
    "  +---+",
    "  ```",
    "~~~bob",
    "+---+",
    "| B |",
    "+---+",
    "~~~",
    "```python",
    "print('ignore ```svgbob``` inside')",
    "```",
    "```svgbob",
    "| unclosed |",
  ].join("\n");

  const res = await postMcp({
    jsonrpc: "2.0",
    id: 7,
    method: "tools/call",
    params: { name: "list_markdown_blocks", arguments: { markdown_text: md } },
  });
  const json = await res.json();
  const sc = json.result.structuredContent;
  assert.equal(sc.block_count, 2);
  assert.equal(sc.blocks[0].language, "svgbob");
  assert.equal(sc.blocks[0].info_string, "svgbob title=demo");
  assert.equal(sc.blocks[0].source, "+---+\n| A |\n+---+");
  assert.equal(sc.blocks[1].language, "bob");
  assert.equal(sc.blocks[1].source, "+---+\n| B |\n+---+");
});

await test("render_markdown_text inline_svg strips blank lines inside <svg>", async () => {
  const md = "# Title\n\n```svgbob\n+---+\n| X |\n+---+\n```\n";
  const res = await postMcp({
    jsonrpc: "2.0",
    id: 8,
    method: "tools/call",
    params: {
      name: "render_markdown_text",
      arguments: { markdown_text: md, output_mode: "inline_svg" },
    },
  });
  const sc = (await res.json()).result.structuredContent;
  assert.equal(sc.blocks_found, 1);
  assert.equal(sc.blocks_rendered, 1);
  const svgStart = sc.markdown.indexOf("<svg");
  const svgEnd = sc.markdown.indexOf("</svg>") + "</svg>".length;
  const svgPart = sc.markdown.slice(svgStart, svgEnd);
  assert.ok(!/\n\s*\n/.test(svgPart), "SVG must not contain blank lines");
  assert.ok(sanitizeSvgForMarkdown("a\n  \nb") === "a\nb");
});

await test("render_markdown_text keep_source is idempotent and cleans up when false", async () => {
  const md = "```svgbob\n+---+\n| Z |\n+---+\n```\n";

  const first = await postMcp({
    jsonrpc: "2.0",
    id: 9,
    method: "tools/call",
    params: {
      name: "render_markdown_text",
      arguments: { markdown_text: md, keep_source: true, output_mode: "inline_svg" },
    },
  });
  const firstMd = (await first.json()).result.structuredContent.markdown;
  assert.ok(firstMd.includes("<!-- svgbob-mcp:start -->"));
  assert.ok(firstMd.includes("<!-- svgbob-mcp:end -->"));
  assert.ok(firstMd.includes("```svgbob"));

  const second = await postMcp({
    jsonrpc: "2.0",
    id: 10,
    method: "tools/call",
    params: {
      name: "render_markdown_text",
      arguments: { markdown_text: firstMd, keep_source: true, output_mode: "inline_svg" },
    },
  });
  const secondMd = (await second.json()).result.structuredContent.markdown;
  assert.equal(secondMd, firstMd, "keep_source=true must be idempotent");

  const cleaned = await postMcp({
    jsonrpc: "2.0",
    id: 11,
    method: "tools/call",
    params: {
      name: "render_markdown_text",
      arguments: { markdown_text: secondMd, keep_source: false, output_mode: "inline_svg" },
    },
  });
  const cleanedMd = (await cleaned.json()).result.structuredContent.markdown;
  assert.ok(!cleanedMd.includes("<!-- svgbob-mcp:start -->"));
  assert.ok(!cleanedMd.includes("<!-- svgbob-mcp:end -->"));
  assert.equal((cleanedMd.match(/<svg/g) ?? []).length, 1);
});

await test("render_markdown_text data_uri mode and block limit (10)", async () => {
  const md = "```svgbob\n+---+\n| D |\n+---+\n```";
  const res = await postMcp({
    jsonrpc: "2.0",
    id: 12,
    method: "tools/call",
    params: {
      name: "render_markdown_text",
      arguments: { markdown_text: md, output_mode: "data_uri" },
    },
  });
  const sc = (await res.json()).result.structuredContent;
  assert.ok(sc.markdown.startsWith("![svgbob diagram 1](data:image/svg+xml;base64,"));
  const b64 = sc.markdown.match(/base64,([^)]+)\)/)[1];
  const decoded = Buffer.from(b64, "base64").toString("utf-8");
  assert.ok(decoded.startsWith("<svg"));

  const tooMany = Array.from({ length: 11 }, () => "```svgbob\n+-+\n```").join("\n");
  const errRes = await postMcp({
    jsonrpc: "2.0",
    id: 13,
    method: "tools/call",
    params: { name: "render_markdown_text", arguments: { markdown_text: tooMany } },
  });
  const errJson = await errRes.json();
  assert.equal(errJson.result.isError, true);
  assert.ok(errJson.result.content[0].text.includes("10"));

  const tooBigMd = "x".repeat(100_001);
  const bigMdRes = await postMcp({
    jsonrpc: "2.0",
    id: 130,
    method: "tools/call",
    params: { name: "list_markdown_blocks", arguments: { markdown_text: tooBigMd } },
  });
  const bigMdJson = await bigMdRes.json();
  assert.equal(bigMdJson.result.isError, true);
  assert.ok(bigMdJson.result.content[0].text.includes("100000"));
});

await test("applySvgOptions leaves SVG untouched when no options given", () => {
  const sample = '<svg width="10" height="10"></svg>';
  assert.equal(applySvgOptions(sample, null), sample);
});

await test("unknown tool and prototype property lookup return JSON-RPC -32602 error", async () => {
  for (const name of ["render_markdown_file", "constructor", "toString", "hasOwnProperty"]) {
    const res = await postMcp({
      jsonrpc: "2.0",
      id: 14,
      method: "tools/call",
      params: { name, arguments: {} },
    });
    const json = await res.json();
    assert.equal(json.error.code, -32602, `expected -32602 for ${name}`);
  }
});

console.log(`\nAll ${passed} tests passed.`);
