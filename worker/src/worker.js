/**
 * Stateless Cloudflare Worker MCP server for svgbob-mcp.
 *
 * Uses raw `svgbob-wasm@1.0.0` (`svgbob_wasm_bg.wasm`) with zero runtime
 * dependencies and pure Web Standard APIs only.
 */

import "./mathjax_shim.js";
import wasmModule from "./svgbob_wasm_bg.wasm";
import { mathjax } from "mathjax-full/js/mathjax.js";
import { TeX } from "mathjax-full/js/input/tex.js";
import { SVG } from "mathjax-full/js/output/svg.js";
import { liteAdaptor } from "mathjax-full/js/adaptors/liteAdaptor.js";
import { RegisterHTMLHandler } from "mathjax-full/js/handlers/html.js";
import "mathjax-full/js/input/tex/base/BaseConfiguration.js";
import "mathjax-full/js/input/tex/ams/AmsConfiguration.js";

const SERVER_NAME = "svgbob-mcp";
const SERVER_VERSION = "0.2.0";
const PROTOCOL_VERSION = "2025-03-26";
const RUNTIME_NAME = "cloudflare-workers-wasm";

const MAX_BODY_BYTES = 256 * 1024;
const MAX_MARKDOWN_CHARS = 100_000;
const MAX_DIAGRAM_CHARS = 6_000;
const MAX_BLOCKS_PER_DOC = 10;
const MAX_TOTAL_DIAGRAM_CHARS = 20_000;
const MAX_SVG_BYTES = 250_000;
const MAX_LATEX_CHARS = 2_000;
const MAX_INLINE_LATEX_CHARS = 500;
const MAX_LATEX_LABELS_PER_DIAGRAM = 20;

const DEFAULT_LANGUAGES = ["svgbob", "bob"];
const LATEX_LANGUAGES = ["latex", "tex", "math"];
const RENDERED_START = "<!-- svgbob-mcp:start -->";
const RENDERED_END = "<!-- svgbob-mcp:end -->";

const DANGEROUS_LATEX_MACRO_RE =
  /\\(?:href|url|style|class|cssId|html|require|input|include|write|openin|openout|read)\b/i;
const INLINE_DOLLAR_RE = /(?<![\\$])\$(?!\$)([^\n$]{1,500}?)(?<!\\)\$(?!\$)/g;
const SVG_OPEN_TAG_RE = /<svg\b([^>]*)>/i;
const SVG_CLOSE_TAG_RE = /<\/svg\s*>/i;

// Initialize MathJax (zero DOM, base + ams only — no html/action/require).
const mathjaxAdaptor = liteAdaptor();
RegisterHTMLHandler(mathjaxAdaptor);
const mathjaxDoc = mathjax.document("", {
  InputJax: new TeX({ packages: ["base", "ams"] }),
  OutputJax: new SVG({ fontCache: "none" }),
});

const HEX_COLOR_RE = /^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/;
const NAMED_COLOR_RE = /^[a-zA-Z]{1,32}$/;
const _NUM = "(?:\\d+(?:\\.\\d+)?|\\.\\d+)";
const _NUM_PCT = `${_NUM}%?`;
const _ALPHA = `${_NUM}%?`;
const FUNC_COLOR_RE = new RegExp(
  `^(?:rgba?\\([ \\t]*${_NUM_PCT}[ \\t]*,[ \\t]*${_NUM_PCT}[ \\t]*,[ \\t]*${_NUM_PCT}(?:[ \\t]*,[ \\t]*${_ALPHA})?[ \\t]*\\)` +
    `|hsla?\\([ \\t]*${_NUM}(?:deg|rad|grad|turn)?[ \\t]*,[ \\t]*${_NUM}%[ \\t]*,[ \\t]*${_NUM}%(?:[ \\t]*,[ \\t]*${_ALPHA})?[ \\t]*\\))$`,
  "i",
);
const FONT_FAMILY_RE = /^[a-zA-Z0-9][a-zA-Z0-9 ,._-]{0,79}$/;
const OPEN_FENCE_RE = /^( {0,3})(`{3,}|~{3,})(.*)$/;
const BEARER_HEADER_RE = /^Bearer (\S+)$/i;

const SERVER_INSTRUCTIONS =
  "Render ASCII/Unicode diagrams (svgbob WebAssembly) and LaTeX math (MathJax SVG) into crisp " +
  "SVG graphics, either standalone (`render_svg`, `render_latex_svg`), as inline `$...$` labels " +
  "inside svgbob diagrams, or inside Markdown fenced code blocks (`svgbob`, `bob`, `latex`, `tex`, `math`). " +
  "All tools return structured JSON suitable for Cloudflare Code Mode scripts. " +
  "This server is running in remote mode: filesystem tools are disabled; " +
  "pass diagram or Markdown text directly.";

// Instantiate WASM once at module scope (zero imports).
const wasmInstance = new WebAssembly.Instance(wasmModule, {});
const wasmExports = wasmInstance.exports;
const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder("utf-8", { ignoreBOM: true, fatal: true });

function renderAsciiRaw(diagram) {
  const inputBytes = textEncoder.encode(diagram);
  const inputPtr = wasmExports.__wbindgen_malloc(inputBytes.length, 1) >>> 0;
  if (inputBytes.length > 0) {
    new Uint8Array(wasmExports.memory.buffer)
      .subarray(inputPtr, inputPtr + inputBytes.length)
      .set(inputBytes);
  }

  const retPtr = wasmExports.__wbindgen_add_to_stack_pointer(-16);
  try {
    wasmExports.render(retPtr, inputPtr, inputBytes.length);
    const view = new DataView(wasmExports.memory.buffer);
    const outPtr = view.getInt32(retPtr, true) >>> 0;
    const outLen = view.getInt32(retPtr + 4, true);
    const svg = textDecoder.decode(
      new Uint8Array(wasmExports.memory.buffer).subarray(outPtr, outPtr + outLen),
    );
    wasmExports.__wbindgen_free(outPtr, outLen, 1);
    return svg;
  } finally {
    wasmExports.__wbindgen_add_to_stack_pointer(16);
  }
}

function isPlainObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function validateCssColor(value, fieldName) {
  if (value === undefined || value === null) return undefined;
  if (typeof value !== "string") {
    throw new Error(`Invalid ${fieldName}: must be a string.`);
  }
  const cleaned = value.trim();
  if (
    HEX_COLOR_RE.test(cleaned) ||
    NAMED_COLOR_RE.test(cleaned) ||
    FUNC_COLOR_RE.test(cleaned)
  ) {
    return cleaned;
  }
  throw new Error(
    `Invalid ${fieldName}: must be a CSS named color, hex (#rgb/#rrggbb/#rrggbbaa), ` +
      "or rgb()/rgba()/hsl()/hsla() value.",
  );
}

function validateOptions(rawOptions) {
  if (rawOptions === undefined || rawOptions === null) {
    return null;
  }
  if (!isPlainObject(rawOptions)) {
    throw new Error("Invalid options: expected an object.");
  }

  const opts = {};

  const background = validateCssColor(rawOptions.background, "background");
  if (background !== undefined) opts.background = background;

  const fillColor = validateCssColor(rawOptions.fill_color, "fill_color");
  if (fillColor !== undefined) opts.fill_color = fillColor;

  const strokeColor = validateCssColor(rawOptions.stroke_color, "stroke_color");
  if (strokeColor !== undefined) opts.stroke_color = strokeColor;

  if (rawOptions.font_family !== undefined && rawOptions.font_family !== null) {
    if (typeof rawOptions.font_family !== "string") {
      throw new Error("Invalid font_family: must be a string.");
    }
    const cleaned = rawOptions.font_family.trim();
    if (!FONT_FAMILY_RE.test(cleaned)) {
      throw new Error(
        "Invalid font_family: only letters, digits, spaces, commas, dots, " +
          "underscores, and hyphens are allowed, and it must start with an alphanumeric.",
      );
    }
    opts.font_family = cleaned;
  }

  if (rawOptions.font_size !== undefined && rawOptions.font_size !== null) {
    const v = rawOptions.font_size;
    if (typeof v !== "number" || !Number.isFinite(v) || !Number.isInteger(v) || v < 4 || v > 200) {
      throw new Error("Invalid font_size: must be an integer between 4 and 200.");
    }
    opts.font_size = v;
  }

  if (rawOptions.scale !== undefined && rawOptions.scale !== null) {
    const v = rawOptions.scale;
    if (typeof v !== "number" || !Number.isFinite(v) || v <= 0 || v > 20) {
      throw new Error("Invalid scale: must be a finite number greater than 0 and at most 20.");
    }
    opts.scale = v;
  }

  if (rawOptions.stroke_width !== undefined && rawOptions.stroke_width !== null) {
    const v = rawOptions.stroke_width;
    if (typeof v !== "number" || !Number.isFinite(v) || v <= 0 || v > 50) {
      throw new Error(
        "Invalid stroke_width: must be a finite number greater than 0 and at most 50.",
      );
    }
    opts.stroke_width = v;
  }

  return Object.keys(opts).length > 0 ? opts : null;
}

function formatNumber(n) {
  return Number.isInteger(n) ? String(n) : String(Number(n.toFixed(4)));
}

function applySvgOptions(svg, options) {
  if (!options) return svg;

  let out = svg;

  // Style rules emitted by svgbob-wasm@1.0.0:
  // line, path, circle, rect, polygon{stroke:black;stroke-width:2;...}
  // text{font-family:Iosevka Fixed, monospace;font-size:14px;}
  // rect.backdrop{stroke:none;fill:transparent;}
  // .filled{fill:black;}
  // .bg_filled{fill:transparent;}
  if (options.stroke_color !== undefined) {
    out = out.replace("stroke:black;", () => `stroke:${options.stroke_color};`);
  }
  if (options.stroke_width !== undefined) {
    out = out.replace("stroke-width:2;", () => `stroke-width:${formatNumber(options.stroke_width)};`);
  }
  if (options.font_family !== undefined) {
    out = out.replace(
      "font-family:Iosevka Fixed, monospace;",
      () => `font-family:${options.font_family};`,
    );
  }
  if (options.font_size !== undefined) {
    out = out.replace("font-size:14px;", () => `font-size:${options.font_size}px;`);
  }
  if (options.background !== undefined) {
    out = out.replace(
      "rect.backdrop{stroke:none;fill:transparent;}",
      () => `rect.backdrop{stroke:none;fill:${options.background};}`,
    );
    out = out.replace(
      ".bg_filled{fill:transparent;}",
      () => `.bg_filled{fill:${options.background};}`,
    );
  }
  if (options.fill_color !== undefined) {
    out = out.replace(".filled{fill:black;}", () => `.filled{fill:${options.fill_color};}`);
  }
  if (options.scale !== undefined && options.scale !== 1) {
    out = out.replace(
      /<svg\b([^>]*?)\bwidth="([0-9.]+)"([^>]*?)\bheight="([0-9.]+)"([^>]*)>/,
      (match, before, wStr, mid, hStr, after) => {
        const w = Number(wStr);
        const h = Number(hStr);
        if (!Number.isFinite(w) || !Number.isFinite(h)) return match;
        const scaledW = formatNumber(w * options.scale);
        const scaledH = formatNumber(h * options.scale);
        const hasViewBox = /\bviewBox=/i.test(before + mid + after);
        const viewBoxAttr = hasViewBox ? "" : ` viewBox="0 0 ${wStr} ${hStr}"`;
        return `<svg${before}width="${scaledW}"${mid}height="${scaledH}"${viewBoxAttr}${after}>`;
      },
    );
  }

  return out;
}

function renderSvgInternal(diagram, options) {
  if (typeof diagram !== "string") {
    throw new Error("Invalid diagram: must be a string.");
  }
  if (diagram.length > MAX_DIAGRAM_CHARS) {
    throw new Error(
      `Diagram exceeds maximum allowed size of ${MAX_DIAGRAM_CHARS} characters.`,
    );
  }

  const rawSvg = renderAsciiRaw(diagram).trim();
  if (!rawSvg.includes("<svg")) {
    throw new Error("svgbob did not produce valid SVG output.");
  }
  const styled = applySvgOptions(rawSvg, options);
  const svgByteLen = textEncoder.encode(styled).length;
  if (svgByteLen > MAX_SVG_BYTES) {
    throw new Error(
      `Rendered SVG output (${svgByteLen} bytes) exceeds maximum allowed size of ${MAX_SVG_BYTES} bytes.`,
    );
  }
  return styled;
}

function sanitizeSvgForMarkdown(svg) {
  return svg
    .split(/\r?\n/)
    .filter((line) => line.trim().length > 0)
    .join("\n");
}

function encodeBase64Utf8(str) {
  const bytes = textEncoder.encode(str);
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

function validateLatexInput(latex, maxChars = MAX_LATEX_CHARS) {
  if (typeof latex !== "string" || latex.trim().length === 0) {
    throw new Error("LaTeX expression must be a non-empty string.");
  }
  if (latex.length > maxChars) {
    throw new Error(`LaTeX expression exceeds maximum allowed size of ${maxChars} characters.`);
  }
  if (DANGEROUS_LATEX_MACRO_RE.test(latex)) {
    throw new Error("LaTeX expression contains a disallowed macro.");
  }
  return latex.trim();
}

function extractSvgAttr(attrs, name) {
  const m = new RegExp(`\\b${name}\\s*=\\s*"([^"]*)"`).exec(attrs);
  return m ? m[1] : null;
}

function parseSvgDimPx(raw, fontSize) {
  if (!raw) return null;
  const m = /([+-]?\d+(?:\.\d+)?)(ex|em|px)?/i.exec(raw);
  if (!m) return null;
  const val = Number(m[1]);
  const unit = (m[2] || "px").toLowerCase();
  if (unit === "ex") return val * fontSize * 0.5;
  if (unit === "em") return val * fontSize;
  return val;
}

function renderLatexToSvg(
  latex,
  { display = true, color = null, background = null, font_size = null } = {},
) {
  const cleaned = validateLatexInput(latex, MAX_LATEX_CHARS);
  const safeColor = validateCssColor(color, "color") || "#000000";
  const safeBg = validateCssColor(background, "background");
  if (font_size !== null && font_size !== undefined) {
    if (!Number.isInteger(font_size) || font_size < 4 || font_size > 200) {
      throw new Error("Invalid font_size: must be an integer between 4 and 200.");
    }
  }
  const size = font_size ?? (display ? 18 : 14);

  let rawOutput;
  try {
    const node = mathjaxDoc.convert(cleaned, {
      display: Boolean(display),
      em: size,
      ex: size * 0.5,
      containerWidth: 80 * size,
    });
    rawOutput = mathjaxAdaptor.innerHTML(node);
  } catch (err) {
    throw new Error(`Failed to render LaTeX expression: ${err?.message || String(err)}`);
  }

  const openMatch = SVG_OPEN_TAG_RE.exec(rawOutput);
  const closeMatch = SVG_CLOSE_TAG_RE.exec(rawOutput);
  if (!openMatch || !closeMatch) {
    throw new Error("LaTeX renderer did not produce valid SVG output.");
  }

  let svg = rawOutput.slice(openMatch.index, closeMatch.index + closeMatch[0].length);
  svg = svg.replace(/currentColor/g, () => safeColor);

  if (safeBg) {
    const m = SVG_OPEN_TAG_RE.exec(svg);
    if (m) {
      const vb = extractSvgAttr(m[1], "viewBox");
      let rect = `<rect width="100%" height="100%" fill="${safeBg}"/>`;
      if (vb) {
        const parts = vb.trim().split(/\s+/);
        if (parts.length === 4) {
          rect = `<rect x="${parts[0]}" y="${parts[1]}" width="${parts[2]}" height="${parts[3]}" fill="${safeBg}"/>`;
        }
      }
      const insertAt = m.index + m[0].length;
      svg = svg.slice(0, insertAt) + rect + svg.slice(insertAt);
    }
  }

  if (textEncoder.encode(svg).length > MAX_SVG_BYTES) {
    throw new Error(`Rendered LaTeX SVG exceeds maximum allowed size of ${MAX_SVG_BYTES} bytes.`);
  }
  return svg;
}

function makeSameLengthToken(index, targetLen) {
  const core = `ZM${index}M`;
  if (core.length >= targetLen) return core;
  return `${core}${"Q".repeat(targetLen - core.length - 1)}Z`;
}

function substituteInlineLatexPlaceholders(diagram) {
  const replacements = [];
  const modified = diagram.replace(INLINE_DOLLAR_RE, (full, rawExpr) => {
    const expr = rawExpr.trim();
    if (!expr) return full;
    if (expr.length > MAX_INLINE_LATEX_CHARS) {
      throw new Error(
        `Inline LaTeX label exceeds maximum of ${MAX_INLINE_LATEX_CHARS} characters.`,
      );
    }
    if (replacements.length >= MAX_LATEX_LABELS_PER_DIAGRAM) {
      throw new Error(
        `Diagram exceeds maximum of ${MAX_LATEX_LABELS_PER_DIAGRAM} inline LaTeX labels.`,
      );
    }
    validateLatexInput(expr, MAX_INLINE_LATEX_CHARS);
    const token = makeSameLengthToken(replacements.length, full.length);
    replacements.push([token, expr]);
    return token;
  });
  return { diagram: modified, replacements };
}

function injectLatexIntoSvgbobSvg(svg, replacements, { color = null, font_size = null } = {}) {
  if (!replacements || replacements.length === 0) return svg;
  const targetFontSize = font_size ?? 14;
  let result = svg;

  for (const [token, expr] of replacements) {
    const mathSvg = renderLatexToSvg(expr, {
      display: false,
      color,
      font_size: targetFontSize,
    });
    const openMatch = SVG_OPEN_TAG_RE.exec(mathSvg);
    const closeMatch = SVG_CLOSE_TAG_RE.exec(mathSvg);
    if (!openMatch || !closeMatch) {
      throw new Error(`Invalid SVG produced for inline LaTeX: ${expr}`);
    }
    const vb = extractSvgAttr(openMatch[1], "viewBox") || "";
    const w =
      parseSvgDimPx(extractSvgAttr(openMatch[1], "width"), targetFontSize) || targetFontSize * 2;
    const h =
      parseSvgDimPx(extractSvgAttr(openMatch[1], "height"), targetFontSize) || targetFontSize;
    const inner = mathSvg.slice(openMatch.index + openMatch[0].length, closeMatch.index);
    const vbAttr = vb ? ` viewBox="${vb}"` : "";
    const escapedToken = token.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const textRe = new RegExp(
      `<text\\s+[^>]*?x="([+-]?\\d+(?:\\.\\d+)?)"[^>]*?y="([+-]?\\d+(?:\\.\\d+)?)"[^>]*>${escapedToken}</text>`,
    );
    result = result.replace(textRe, (_full, rawX, rawY) => {
      const x = Number(rawX);
      const y = Number(rawY);
      const topY = y - h * 0.78;
      return `<svg x="${x}" y="${topY.toFixed(2)}" width="${w.toFixed(2)}" height="${h.toFixed(2)}"${vbAttr}>${inner}</svg>`;
    });
  }

  return result;
}

function normalizeLanguages(languages, includeLatex = true) {
  if (languages === undefined || languages === null) {
    return includeLatex ? [...DEFAULT_LANGUAGES, ...LATEX_LANGUAGES] : DEFAULT_LANGUAGES;
  }
  if (!Array.isArray(languages)) {
    throw new Error("Invalid languages: expected an array of non-empty strings.");
  }
  const normalized = [];
  for (const lang of languages) {
    if (typeof lang !== "string") {
      throw new Error("Invalid languages: all entries must be strings.");
    }
    const cleaned = lang.trim().toLowerCase();
    if (cleaned.length > 0) {
      normalized.push(cleaned);
    }
  }
  if (normalized.length === 0) {
    throw new Error("languages must contain at least one non-empty language tag.");
  }
  return normalized;
}

function splitLinesPreservingUnicode(text) {
  const lineEnding = text.includes("\r\n") ? "\r\n" : "\n";
  const normalized = text.replace(/\r\n/g, "\n");
  const hadTrailingNewline = normalized.endsWith("\n");
  const lines = normalized.split("\n");
  if (hadTrailingNewline) {
    lines.pop();
  }
  return { lines, lineEnding, hadTrailingNewline };
}

function isClosingFence(line, fenceChar, minLength) {
  const stripped = line.replace(/^ +/, "");
  if (line.length - stripped.length > 3) {
    return false;
  }
  const re = new RegExp(`^${fenceChar === "`" ? "`" : "~"}{${minLength},}[ \\t]*$`);
  return re.test(stripped);
}

function stripLeadingIndent(line, indent) {
  if (indent <= 0) return line;
  let removed = 0;
  while (removed < indent && removed < line.length && line[removed] === " ") {
    removed += 1;
  }
  return line.slice(removed);
}

function parseFences(lines, languages) {
  const allowed = new Set(languages);
  const results = [];
  let i = 0;
  const total = lines.length;
  let blockIndex = 0;

  while (i < total) {
    const match = OPEN_FENCE_RE.exec(lines[i]);
    if (!match) {
      i += 1;
      continue;
    }

    const openingIndent = match[1].length;
    const fence = match[2];
    const infoString = match[3].trim();
    const fenceChar = fence[0];
    const fenceLen = fence.length;

    // CommonMark 4.5: backtick fence info strings cannot contain backticks.
    if (fenceChar === "`" && infoString.includes("`")) {
      i += 1;
      continue;
    }

    let j = i + 1;
    while (j < total && !isClosingFence(lines[j], fenceChar, fenceLen)) {
      j += 1;
    }

    if (j >= total) {
      // Unclosed fence; treat rest of document as literal.
      break;
    }

    const langToken = infoString ? infoString.split(/\s+/, 1)[0].toLowerCase() : "";
    if (allowed.has(langToken)) {
      blockIndex += 1;
      const bodyLines = lines
        .slice(i + 1, j)
        .map((line) => stripLeadingIndent(line, openingIndent));
      results.push({
        block: {
          index: blockIndex,
          kind: LATEX_LANGUAGES.includes(langToken) ? "latex" : "svgbob",
          language: langToken,
          info_string: infoString,
          start_line: i + 1,
          end_line: j + 1,
          source: bodyLines.join("\n"),
        },
        startIdx: i,
        endIdx: j,
      });
    }

    i = j + 1;
  }

  return results;
}

function findExistingMarkerSpan(lines, afterIdx) {
  let cursor = afterIdx + 1;
  while (cursor < lines.length && lines[cursor].trim() === "") {
    cursor += 1;
  }
  if (cursor >= lines.length || lines[cursor].trim() !== RENDERED_START) {
    return null;
  }

  let endCursor = cursor + 1;
  while (endCursor < lines.length) {
    if (lines[endCursor].trim() === RENDERED_END) {
      return [afterIdx + 1, endCursor];
    }
    endCursor += 1;
  }
  return null;
}

function countLines(text) {
  if (text.length === 0) return 0;
  return text.split(/\r?\n/).length;
}

function handleRenderSvg(args) {
  if (!isPlainObject(args) || args.diagram === undefined) {
    throw new Error("Missing required parameter 'diagram'.");
  }
  const renderLatex = args.render_latex === undefined ? true : args.render_latex;
  if (typeof renderLatex !== "boolean") {
    throw new Error("Invalid render_latex: must be a boolean.");
  }
  const options = validateOptions(args.options);
  if (typeof args.diagram !== "string") {
    throw new Error("Invalid diagram: must be a string.");
  }
  let diagramForBob = args.diagram;
  let replacements = [];
  if (renderLatex) {
    const sub = substituteInlineLatexPlaceholders(args.diagram);
    diagramForBob = sub.diagram;
    replacements = sub.replacements;
  }
  let svg = renderSvgInternal(diagramForBob, options);
  if (replacements.length > 0) {
    svg = injectLatexIntoSvgbobSvg(svg, replacements, {
      color: options?.stroke_color ?? null,
      font_size: options?.font_size ?? null,
    });
  }
  return {
    svg,
    char_count: svg.length,
    line_count: countLines(svg),
    svgbob_bin: null,
  };
}

function handleRenderLatexSvg(args) {
  if (!isPlainObject(args) || args.latex === undefined) {
    throw new Error("Missing required parameter 'latex'.");
  }
  const display = args.display === undefined ? true : args.display;
  if (typeof display !== "boolean") {
    throw new Error("Invalid display: must be a boolean.");
  }
  const svg = renderLatexToSvg(args.latex, {
    display,
    color: args.color ?? null,
    background: args.background ?? null,
    font_size: args.font_size ?? null,
  });
  return {
    svg,
    char_count: svg.length,
    line_count: countLines(svg),
    display,
    engine: "mathjax-full",
  };
}

function handleListMarkdownBlocks(args) {
  if (!isPlainObject(args) || typeof args.markdown_text !== "string") {
    throw new Error("Missing required string parameter 'markdown_text'.");
  }
  if (args.markdown_text.length > MAX_MARKDOWN_CHARS) {
    throw new Error(
      `markdown_text exceeds maximum allowed size of ${MAX_MARKDOWN_CHARS} characters.`,
    );
  }
  const includeLatex = args.include_latex === undefined ? true : args.include_latex;
  if (typeof includeLatex !== "boolean") {
    throw new Error("Invalid include_latex: must be a boolean.");
  }
  const langs = normalizeLanguages(args.languages, includeLatex);
  const { lines } = splitLinesPreservingUnicode(args.markdown_text);
  const blocks = parseFences(lines, langs).map((parsed) => parsed.block);
  return {
    source: "<text>",
    block_count: blocks.length,
    blocks,
  };
}

function handleRenderMarkdownText(args) {
  if (!isPlainObject(args) || typeof args.markdown_text !== "string") {
    throw new Error("Missing required string parameter 'markdown_text'.");
  }
  if (args.markdown_text.length > MAX_MARKDOWN_CHARS) {
    throw new Error(
      `markdown_text exceeds maximum allowed size of ${MAX_MARKDOWN_CHARS} characters.`,
    );
  }

  const outputMode = args.output_mode === undefined ? "inline_svg" : args.output_mode;
  if (outputMode !== "inline_svg" && outputMode !== "data_uri") {
    throw new Error(
      `Invalid output_mode '${String(outputMode)}': must be 'inline_svg' or 'data_uri'.`,
    );
  }

  const keepSource = args.keep_source === undefined ? false : args.keep_source;
  if (typeof keepSource !== "boolean") {
    throw new Error("Invalid keep_source: must be a boolean.");
  }

  const includeLatex = args.include_latex === undefined ? true : args.include_latex;
  if (typeof includeLatex !== "boolean") {
    throw new Error("Invalid include_latex: must be a boolean.");
  }

  const options = validateOptions(args.options);
  const langs = normalizeLanguages(args.languages, includeLatex);
  const { lines, lineEnding, hadTrailingNewline } = splitLinesPreservingUnicode(
    args.markdown_text,
  );
  const fences = parseFences(lines, langs);

  if (fences.length === 0) {
    return {
      markdown: args.markdown_text,
      blocks_found: 0,
      blocks_rendered: 0,
      output_mode: outputMode,
      keep_source: keepSource,
      written_path: null,
      dry_run: true,
      blocks: [],
    };
  }

  if (fences.length > MAX_BLOCKS_PER_DOC) {
    throw new Error(
      `Document contains ${fences.length} svgbob blocks, exceeding limit of ${MAX_BLOCKS_PER_DOC}.`,
    );
  }

  let totalDiagramChars = 0;
  for (const parsed of fences) {
    totalDiagramChars += parsed.block.source.length;
    if (totalDiagramChars > MAX_TOTAL_DIAGRAM_CHARS) {
      throw new Error(
        `Combined diagram content exceeds maximum allowed budget of ${MAX_TOTAL_DIAGRAM_CHARS} characters per request.`,
      );
    }
  }

  const outLines = [];
  const renderedInfos = [];
  let cursor = 0;

  for (const parsed of fences) {
    const block = parsed.block;
    outLines.push(...lines.slice(cursor, parsed.startIdx));

    let svg;
    if (block.kind === "latex") {
      svg = renderLatexToSvg(block.source, {
        display: true,
        color: options?.stroke_color ?? null,
        background: options?.background ?? null,
        font_size: options?.font_size ?? null,
      });
    } else {
      let diagramForBob = block.source;
      let replacements = [];
      if (includeLatex) {
        const sub = substituteInlineLatexPlaceholders(block.source);
        diagramForBob = sub.diagram;
        replacements = sub.replacements;
      }
      svg = renderSvgInternal(diagramForBob, options);
      if (replacements.length > 0) {
        svg = injectLatexIntoSvgbobSvg(svg, replacements, {
          color: options?.stroke_color ?? null,
          font_size: options?.font_size ?? null,
        });
      }
    }
    const label =
      block.kind === "latex"
        ? `latex equation ${block.index}`
        : `svgbob diagram ${block.index}`;
    const renderedMd =
      outputMode === "inline_svg"
        ? sanitizeSvgForMarkdown(svg)
        : `![${label}](data:image/svg+xml;base64,${encodeBase64Utf8(svg)})`;

    const existing = findExistingMarkerSpan(lines, parsed.endIdx);

    if (keepSource) {
      outLines.push(...lines.slice(parsed.startIdx, parsed.endIdx + 1));
      outLines.push("");
      outLines.push(RENDERED_START);
      outLines.push(...renderedMd.split(/\r?\n/));
      outLines.push(RENDERED_END);
    } else {
      outLines.push(...renderedMd.split(/\r?\n/));
    }

    cursor = existing !== null ? existing[1] + 1 : parsed.endIdx + 1;

    renderedInfos.push({
      index: block.index,
      kind: block.kind,
      language: block.language,
      start_line: block.start_line,
      end_line: block.end_line,
      output_mode: outputMode,
      svg_path: null,
      svg_bytes: textEncoder.encode(svg).length,
    });
  }

  outLines.push(...lines.slice(cursor));

  let resultText = outLines.join(lineEnding);
  if (hadTrailingNewline) {
    resultText += lineEnding;
  }

  return {
    markdown: resultText,
    blocks_found: fences.length,
    blocks_rendered: renderedInfos.length,
    output_mode: outputMode,
    keep_source: keepSource,
    written_path: null,
    dry_run: true,
    blocks: renderedInfos,
  };
}

function handleCheckSvgbobEnv() {
  return {
    available: true,
    binary_path: null,
    version: `svgbob-wasm@1.0.0 (${RUNTIME_NAME})`,
    install_hint: null,
  };
}

const RENDER_OPTIONS_SCHEMA = {
  type: ["object", "null"],
  description:
    "Optional validated svgbob styling options (post-processed safely onto SVG output).",
  properties: {
    background: {
      type: ["string", "null"],
      description: "Backdrop background fill color (default in svgbob-wasm: 'transparent').",
    },
    fill_color: {
      type: ["string", "null"],
      description: "Fill color for solid shapes (default in svgbob: 'black').",
    },
    font_family: {
      type: ["string", "null"],
      description: "Font family for text labels (default in svgbob-wasm: 'Iosevka Fixed, monospace').",
    },
    font_size: {
      type: ["integer", "null"],
      minimum: 4,
      maximum: 200,
      description: "Font size in pixels (default in svgbob: 14, range: 4-200).",
    },
    scale: {
      type: ["number", "null"],
      exclusiveMinimum: 0,
      maximum: 20,
      description: "Scale factor for SVG width and height dimensions (default: 1, range: (0, 20]).",
    },
    stroke_color: {
      type: ["string", "null"],
      description: "Stroke color for lines and shapes (default in svgbob: 'black').",
    },
    stroke_width: {
      type: ["number", "null"],
      exclusiveMinimum: 0,
      maximum: 50,
      description: "Stroke width for lines and shapes (default in svgbob: 2, range: (0, 50]).",
    },
  },
  additionalProperties: false,
};

const READ_ONLY_ANNOTATIONS = {
  readOnlyHint: true,
  destructiveHint: false,
  idempotentHint: true,
  openWorldHint: false,
};

const TOOLS = [
  {
    name: "render_svg",
    description: "Render a single ASCII/Unicode diagram string into SVG using svgbob.",
    inputSchema: {
      type: "object",
      properties: {
        diagram: {
          type: "string",
          description: `ASCII or Unicode diagram source text to render with svgbob (max ${MAX_DIAGRAM_CHARS} chars).`,
        },
        options: RENDER_OPTIONS_SCHEMA,
        render_latex: {
          type: "boolean",
          default: true,
          description: "Render inline $...$ LaTeX math labels inside the diagram.",
        },
      },
      required: ["diagram"],
    },
    outputSchema: {
      type: "object",
      properties: {
        svg: { type: "string", description: "Rendered SVG markup." },
        char_count: { type: "integer", description: "Number of characters in the SVG output." },
        line_count: { type: "integer", description: "Number of lines in the SVG output." },
        svgbob_bin: {
          type: ["string", "null"],
          description: "Always null in remote Cloudflare Worker mode.",
        },
      },
      required: ["svg", "char_count", "line_count", "svgbob_bin"],
    },
    annotations: READ_ONLY_ANNOTATIONS,
  },
  {
    name: "list_markdown_blocks",
    description: "List fenced svgbob code blocks found in Markdown text.",
    inputSchema: {
      type: "object",
      properties: {
        markdown_text: {
          type: "string",
          description: "Inline Markdown content to inspect.",
        },
        languages: {
          type: ["array", "null"],
          items: { type: "string" },
          description:
            "Fence language tags to match (default: ['svgbob', 'bob', 'latex', 'tex', 'math']).",
        },
        include_latex: {
          type: "boolean",
          default: true,
          description: "Also match fenced latex/tex/math blocks.",
        },
      },
      required: ["markdown_text"],
    },
    outputSchema: {
      type: "object",
      properties: {
        source: { type: "string", description: "Always '<text>' for inline Markdown input." },
        block_count: { type: "integer", description: "Number of matching fenced blocks found." },
        blocks: {
          type: "array",
          description: "Extracted fenced svgbob/LaTeX blocks.",
          items: {
            type: "object",
            properties: {
              index: { type: "integer" },
              kind: { type: "string", enum: ["svgbob", "latex"] },
              language: { type: "string" },
              info_string: { type: "string" },
              start_line: { type: "integer" },
              end_line: { type: "integer" },
              source: { type: "string" },
            },
            required: [
              "index",
              "kind",
              "language",
              "info_string",
              "start_line",
              "end_line",
              "source",
            ],
          },
        },
      },
      required: ["source", "block_count", "blocks"],
    },
    annotations: READ_ONLY_ANNOTATIONS,
  },
  {
    name: "render_markdown_text",
    description:
      "Render fenced svgbob blocks in a Markdown string and return the updated Markdown.",
    inputSchema: {
      type: "object",
      properties: {
        markdown_text: {
          type: "string",
          description: "Markdown document containing fenced svgbob/bob blocks.",
        },
        output_mode: {
          type: "string",
          enum: ["inline_svg", "data_uri"],
          default: "inline_svg",
          description: "How to embed rendered SVG: 'inline_svg' or 'data_uri'.",
        },
        keep_source: {
          type: "boolean",
          default: false,
          description:
            "Preserve the original fenced code block and wrap rendered output " +
            "in idempotent <!-- svgbob-mcp:start/end --> markers.",
        },
        options: RENDER_OPTIONS_SCHEMA,
        languages: {
          type: ["array", "null"],
          items: { type: "string" },
          description:
            "Fence language tags to match (default: ['svgbob', 'bob', 'latex', 'tex', 'math']).",
        },
        include_latex: {
          type: "boolean",
          default: true,
          description: "Also render fenced latex/tex/math blocks and inline $...$ labels.",
        },
      },
      required: ["markdown_text"],
    },
    outputSchema: {
      type: "object",
      properties: {
        markdown: { type: "string", description: "Transformed Markdown content." },
        blocks_found: { type: "integer", description: "Number of matching fenced blocks found." },
        blocks_rendered: { type: "integer", description: "Number of blocks rendered to SVG." },
        output_mode: { type: "string", enum: ["inline_svg", "data_uri"] },
        keep_source: { type: "boolean" },
        written_path: { type: ["string", "null"] },
        dry_run: { type: "boolean" },
        blocks: {
          type: "array",
          items: {
            type: "object",
            properties: {
              index: { type: "integer" },
              language: { type: "string" },
              start_line: { type: "integer" },
              end_line: { type: "integer" },
              output_mode: { type: "string", enum: ["inline_svg", "data_uri"] },
              svg_path: { type: ["string", "null"] },
              svg_bytes: { type: "integer" },
            },
            required: [
              "index",
              "language",
              "start_line",
              "end_line",
              "output_mode",
              "svg_path",
              "svg_bytes",
            ],
          },
        },
      },
      required: [
        "markdown",
        "blocks_found",
        "blocks_rendered",
        "output_mode",
        "keep_source",
        "written_path",
        "dry_run",
        "blocks",
      ],
    },
    annotations: READ_ONLY_ANNOTATIONS,
  },
  {
    name: "render_latex_svg",
    description: "Render a standalone LaTeX math expression into SVG using MathJax.",
    inputSchema: {
      type: "object",
      properties: {
        latex: {
          type: "string",
          description: "LaTeX math expression to render to standalone SVG.",
        },
        display: {
          type: "boolean",
          description:
            "True for display (block) math style, false for inline math (default: true).",
        },
        color: {
          type: ["string", "null"],
          description: "Optional validated CSS text/symbol color (default: '#000000').",
        },
        background: {
          type: ["string", "null"],
          description: "Optional validated CSS backdrop color (default: transparent).",
        },
        font_size: {
          type: ["integer", "null"],
          minimum: 4,
          maximum: 200,
          description: "Font size in pixels (4-200).",
        },
      },
      required: ["latex"],
      additionalProperties: false,
    },
    outputSchema: {
      type: "object",
      properties: {
        svg: { type: "string" },
        char_count: { type: "integer" },
        line_count: { type: "integer" },
        display: { type: "boolean" },
        engine: { type: "string" },
      },
      required: ["svg", "char_count", "line_count", "display", "engine"],
    },
    annotations: READ_ONLY_ANNOTATIONS,
  },
  {
    name: "check_svgbob_env",
    description: "Check whether the svgbob WASM renderer is available in this runtime.",
    inputSchema: {
      type: "object",
      properties: {},
    },
    outputSchema: {
      type: "object",
      properties: {
        available: { type: "boolean" },
        binary_path: { type: ["string", "null"] },
        version: { type: ["string", "null"] },
        install_hint: { type: ["string", "null"] },
      },
      required: ["available", "binary_path", "version", "install_hint"],
    },
    annotations: READ_ONLY_ANNOTATIONS,
  },
];

const TOOL_HANDLERS = Object.assign(Object.create(null), {
  render_svg: handleRenderSvg,
  render_latex_svg: handleRenderLatexSvg,
  list_markdown_blocks: handleListMarkdownBlocks,
  render_markdown_text: handleRenderMarkdownText,
  check_svgbob_env: handleCheckSvgbobEnv,
});

async function timingSafeEqualStr(a, b) {
  const [digestA, digestB] = await Promise.all([
    crypto.subtle.digest("SHA-256", textEncoder.encode(a)),
    crypto.subtle.digest("SHA-256", textEncoder.encode(b)),
  ]);
  if (typeof crypto.subtle.timingSafeEqual === "function") {
    return crypto.subtle.timingSafeEqual(digestA, digestB);
  }
  const viewA = new Uint8Array(digestA);
  const viewB = new Uint8Array(digestB);
  let diff = 0;
  for (let i = 0; i < viewA.length; i += 1) {
    diff |= viewA[i] ^ viewB[i];
  }
  return diff === 0;
}

async function authorizeRequest(request, env) {
  const expectedToken = env?.MCP_AUTH_TOKEN;
  if (typeof expectedToken !== "string" || expectedToken.length === 0) {
    return { ok: false, status: 503, message: "Service unavailable: auth token is not configured." };
  }
  const authHeader = request.headers.get("Authorization") ?? "";
  const match = BEARER_HEADER_RE.exec(authHeader);
  if (!match) {
    return { ok: false, status: 401, message: "Unauthorized: missing or invalid bearer token." };
  }
  const ok = await timingSafeEqualStr(match[1], expectedToken);
  if (!ok) {
    return { ok: false, status: 401, message: "Unauthorized: missing or invalid bearer token." };
  }
  return { ok: true, status: 200, message: "" };
}

function jsonResponse(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "X-Content-Type-Options": "nosniff",
      "Cache-Control": "no-store",
      ...extraHeaders,
    },
  });
}

function isValidJsonRpcId(id) {
  return id === null || typeof id === "string" || (typeof id === "number" && Number.isFinite(id));
}

function isJsonContentType(request) {
  const contentType = request.headers.get("Content-Type") ?? "";
  const mediaType = contentType.split(";", 1)[0].trim().toLowerCase();
  return mediaType === "application/json";
}

async function readJsonBodyWithLimit(request, maxBytes) {
  const contentLengthHeader = request.headers.get("Content-Length");
  if (contentLengthHeader !== null) {
    const declaredLength = Number(contentLengthHeader);
    if (Number.isFinite(declaredLength) && declaredLength > maxBytes) {
      return { ok: false, status: 413, code: -32600, message: "Payload too large." };
    }
  }

  if (!request.body) {
    return { ok: false, status: 400, code: -32700, message: "Parse error: empty request body." };
  }

  const reader = request.body.getReader();
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel();
        return { ok: false, status: 413, code: -32600, message: "Payload too large." };
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }

  const combined = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }

  let text;
  try {
    text = textDecoder.decode(combined);
  } catch {
    return { ok: false, status: 400, code: -32700, message: "Parse error: invalid UTF-8." };
  }

  try {
    return { ok: true, value: JSON.parse(text) };
  } catch {
    return { ok: false, status: 400, code: -32700, message: "Parse error: invalid JSON." };
  }
}

function jsonRpcError(id, code, message, status = 200) {
  return jsonResponse(
    {
      jsonrpc: "2.0",
      id: isValidJsonRpcId(id) ? id : null,
      error: { code, message },
    },
    status,
  );
}

function handleJsonRpcMessage(msg) {
  if (!isPlainObject(msg) || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") {
    return jsonRpcError(null, -32600, "Invalid Request", 400);
  }

  const hasId = Object.prototype.hasOwnProperty.call(msg, "id") && msg.id !== undefined;
  if (hasId && !isValidJsonRpcId(msg.id)) {
    return jsonRpcError(null, -32600, "Invalid Request: id must be string, number, or null.", 400);
  }
  const isNotification = !hasId || msg.method.startsWith("notifications/");

  if (isNotification) {
    return new Response(null, {
      status: 202,
      headers: {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
      },
    });
  }

  const id = msg.id;
  const params = msg.params ?? {};

  switch (msg.method) {
    case "initialize":
      return jsonResponse({
        jsonrpc: "2.0",
        id,
        result: {
          protocolVersion: PROTOCOL_VERSION,
          capabilities: { tools: {} },
          serverInfo: {
            name: SERVER_NAME,
            version: SERVER_VERSION,
          },
          instructions: SERVER_INSTRUCTIONS,
        },
      });

    case "ping":
      return jsonResponse({
        jsonrpc: "2.0",
        id,
        result: {},
      });

    case "tools/list":
      return jsonResponse({
        jsonrpc: "2.0",
        id,
        result: {
          tools: TOOLS,
        },
      });

    case "tools/call": {
      if (!isPlainObject(params) || typeof params.name !== "string") {
        return jsonRpcError(id, -32602, "Invalid params: 'name' must be a string.");
      }
      if (!Object.hasOwn(TOOL_HANDLERS, params.name)) {
        return jsonRpcError(id, -32602, `Unknown tool: ${params.name}`);
      }
      const handler = TOOL_HANDLERS[params.name];
      try {
        const result = handler(params.arguments ?? {});
        return jsonResponse({
          jsonrpc: "2.0",
          id,
          result: {
            content: [{ type: "text", text: JSON.stringify(result) }],
            structuredContent: result,
          },
        });
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        return jsonResponse({
          jsonrpc: "2.0",
          id,
          result: {
            content: [{ type: "text", text: message }],
            isError: true,
          },
        });
      }
    }

    default:
      return jsonRpcError(id, -32601, `Method not found: ${msg.method}`);
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const { pathname } = url;

    if (pathname === "/health") {
      if (request.method !== "GET") {
        return jsonResponse({ error: "Method Not Allowed" }, 405, { Allow: "GET" });
      }
      return jsonResponse({
        status: "ok",
        runtime: RUNTIME_NAME,
        version: SERVER_VERSION,
      });
    }

    if (pathname === "/mcp") {
      if (request.method !== "POST") {
        return jsonResponse({ error: "Method Not Allowed" }, 405, { Allow: "POST" });
      }

      const auth = await authorizeRequest(request, env);
      if (!auth.ok) {
        return jsonRpcError(null, -32001, auth.message, auth.status);
      }

      if (!isJsonContentType(request)) {
        return jsonRpcError(
          null,
          -32600,
          "Unsupported Media Type: expected Content-Type: application/json.",
          415,
        );
      }

      const bodyResult = await readJsonBodyWithLimit(request, MAX_BODY_BYTES);
      if (!bodyResult.ok) {
        return jsonRpcError(null, bodyResult.code, bodyResult.message, bodyResult.status);
      }

      return handleJsonRpcMessage(bodyResult.value);
    }

    return jsonResponse({ error: "Not Found" }, 404);
  },
};

export {
  renderAsciiRaw,
  validateOptions,
  applySvgOptions,
  sanitizeSvgForMarkdown,
  parseFences,
  handleRenderSvg,
  handleListMarkdownBlocks,
  handleRenderMarkdownText,
  handleCheckSvgbobEnv,
  timingSafeEqualStr,
};
