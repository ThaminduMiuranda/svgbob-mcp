import { bindings, defineConfig } from "cf/config";

// Copy or configure via environment variables:
//   CLOUDFLARE_ACCOUNT_ID=<your-account-id>
//   SVGBOB_MCP_DOMAIN=svgbob-mcp.example.com
export default defineConfig({
  accountId: process.env.CLOUDFLARE_ACCOUNT_ID ?? "<your-cloudflare-account-id>",
  worker: {
    name: "svgbob-mcp",
    entrypoint: "./src/worker.js",
    compatibilityDate: "2026-12-01",
    domains: [process.env.SVGBOB_MCP_DOMAIN ?? "svgbob-mcp.example.com"],
    observability: {
      enabled: true,
      logs: {
        enabled: true,
        persist: true,
      },
    },
    env: {
      MCP_AUTH_TOKEN: bindings.secret(),
    },
  },
});
