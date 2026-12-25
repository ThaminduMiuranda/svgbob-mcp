import { bindings, defineConfig } from "cf/config";

const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
const domain = process.env.SVGBOB_MCP_DOMAIN;

if (!accountId) {
  throw new Error(
    "Missing CLOUDFLARE_ACCOUNT_ID environment variable. Set it before running cf deploy.",
  );
}

if (!domain) {
  throw new Error(
    "Missing SVGBOB_MCP_DOMAIN environment variable. Set it to your custom domain before running cf deploy.",
  );
}

export default defineConfig({
  accountId,
  worker: {
    name: "svgbob-mcp",
    entrypoint: "./src/worker.js",
    compatibilityDate: "2026-12-01",
    domains: [domain],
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
