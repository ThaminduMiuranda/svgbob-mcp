/**
 * Example: Using svgbob-mcp with Cloudflare Agents SDK and @cloudflare/codemode.
 *
 * Prerequisites:
 *   1. Run svgbob-mcp in safe remote stateless mode (behind Cloudflare Tunnel + Access):
 *        uv run svgbob-mcp \
 *          --transport streamable-http \
 *          --host 127.0.0.1 \
 *          --port 8000 \
 *          --stateless \
 *          --json-response \
 *          --remote \
 *          --allowed-host svgbob.example.com
 *   2. Configure wrangler.jsonc with:
 *        "worker_loaders": [{ "binding": "LOADER" }],
 *        "compatibility_flags": ["nodejs_compat"]
 *   3. Install:
 *        npm install agents @cloudflare/ai-chat @cloudflare/codemode ai
 */

import { AIChatAgent } from "@cloudflare/ai-chat";
import { DynamicWorkerExecutor } from "@cloudflare/codemode";
import { createCodeTool } from "@cloudflare/codemode/ai";
import { convertToModelMessages, streamText } from "ai";

interface Env {
  LOADER: WorkerLoader;
  SVGBOB_MCP_URL: string; // e.g. "https://svgbob.example.com/mcp"
  CF_ACCESS_CLIENT_ID?: string;
  CF_ACCESS_CLIENT_SECRET?: string;
}

export class DiagramAgent extends AIChatAgent<Env> {
  async onStart() {
    const headers: Record<string, string> = {};
    if (this.env.CF_ACCESS_CLIENT_ID && this.env.CF_ACCESS_CLIENT_SECRET) {
      headers["CF-Access-Client-Id"] = this.env.CF_ACCESS_CLIENT_ID;
      headers["CF-Access-Client-Secret"] = this.env.CF_ACCESS_CLIENT_SECRET;
    }

    await this.addMcpServer("svgbob", this.env.SVGBOB_MCP_URL, {
      transport: {
        type: "streamable-http",
        headers,
      },
    });
  }

  async onChatMessage() {
    const executor = new DynamicWorkerExecutor({
      loader: this.env.LOADER,
      globalOutbound: null, // sandbox can only invoke registered MCP tools
    });

    const codemode = createCodeTool({
      tools: {
        ...this.mcp.getAITools(),
      },
      executor,
    });

    const result = streamText({
      model: this.env.MODEL, // replace with your configured AI SDK LanguageModel
      system:
        "You are a documentation assistant. Use codemode to inspect and render " +
        "svgbob diagrams inside Markdown content.",
      messages: await convertToModelMessages(this.messages),
      tools: { codemode },
    });

    return result.toUIMessageStreamResponse();
  }
}

/*
Example script an LLM can run inside Cloudflare Code Mode (or MCP Portal) against
a remote `--remote` server:

async () => {
  const env = await codemode.check_svgbob_env();
  if (!env.available) {
    return { error: "svgbob missing", hint: env.install_hint };
  }

  const md = "# Arch\n\n```svgbob\n+---+     +---+\n| A | --> | B |\n+---+     +---+\n```\n";
  const found = await codemode.list_markdown_blocks({ markdown_text: md });
  if (found.block_count === 0) {
    return { status: "no_blocks" };
  }

  const rendered = await codemode.render_markdown_text({
    markdown_text: md,
    output_mode: "inline_svg",
    keep_source: true,
    options: { font_size: 14, background: "transparent" },
  });

  return {
    blocks_rendered: rendered.blocks_rendered,
    markdown: rendered.markdown,
  };
}
*/
