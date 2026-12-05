(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.ZudolParser = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  const URL_RE = /https?:\/\/[^\s`"'<>)\]|]+/gi;
  const DOMAIN_RE = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$/i;
  const HEADER_CELLS = new Set([
    "alamat",
    "url",
    "final_url",
    "domain",
    "root_domain",
    "situs",
    "website",
    "link",
  ]);

  function cleanToken(raw) {
    return String(raw || "")
      .trim()
      .replace(/^[-*+]\s+/, "")
      .replace(/^\d+\.\s+/, "")
      .replace(/^[`"'<(\[]+|[`"'<>)\],;]+$/g, "")
      .trim();
  }

  function extractHost(raw) {
    const cleaned = cleanToken(raw);
    if (!cleaned) return "";
    try {
      const withScheme = /^https?:\/\//i.test(cleaned) ? cleaned : `https://${cleaned}`;
      const u = new URL(withScheme);
      const host = (u.hostname || "").toLowerCase().replace(/\.$/, "");
      return DOMAIN_RE.test(host) ? host : "";
    } catch (_) {
      return "";
    }
  }

  function formatEntry(raw, granularity) {
    let cleaned = cleanToken(raw);
    if (!cleaned) return "";

    if (cleaned.startsWith("||") && cleaned.endsWith("^")) {
      cleaned = cleaned.slice(2, -1);
    }
    const parts = cleaned.split(/\s+/);
    if (parts.length === 2 && (parts[0] === "0.0.0.0" || parts[0] === "127.0.0.1")) {
      cleaned = parts[1];
    }

    if (granularity === "domain") {
      return extractHost(cleaned);
    }

    if (/^https?:\/\//i.test(cleaned)) {
      try {
        const u = new URL(cleaned);
        if (!DOMAIN_RE.test(u.hostname)) return "";
        return u.href;
      } catch (_) {
        return "";
      }
    }

    const host = extractHost(cleaned);
    return host ? `https://${host}/` : "";
  }

  function parseCsvLine(line) {
    const cells = [];
    let current = "";
    let inQuotes = false;
    for (let i = 0; i < line.length; i++) {
      const ch = line[i];
      if (ch === '"') {
        if (inQuotes && line[i + 1] === '"') {
          current += '"';
          i++;
        } else {
          inQuotes = !inQuotes;
        }
      } else if (ch === "," && !inQuotes) {
        cells.push(current.trim());
        current = "";
      } else {
        current += ch;
      }
    }
    cells.push(current.trim());
    return cells;
  }

  function parseSiteList(content, filename, granularity) {
    const mode = granularity === "domain" ? "domain" : "url";
    const ext = String(filename || "")
      .toLowerCase()
      .split(".")
      .pop();
    const results = [];
    const seen = new Set();

    const addValue = (raw) => {
      const formatted = formatEntry(raw, mode);
      if (!formatted || seen.has(formatted)) return;
      seen.add(formatted);
      results.push(formatted);
    };

    const text = String(content || "").replace(/^\uFEFF/, "");
    if (!text.trim()) {
      return [];
    }

    // 1. JSON array or object with list
    if (ext === "json" || text.trim().startsWith("[") || text.trim().startsWith("{")) {
      try {
        const parsed = JSON.parse(text);
        const list = Array.isArray(parsed)
          ? parsed
          : Array.isArray(parsed.results)
            ? parsed.results
            : Array.isArray(parsed.items)
              ? parsed.items
              : [];
        for (const item of list) {
          if (typeof item === "string") {
            addValue(item);
          } else if (item && typeof item === "object") {
            const preferredKeys =
              mode === "domain"
                ? ["root_domain", "domain", "url", "final_url"]
                : ["url", "final_url", "domain", "root_domain"];
            for (const key of preferredKeys) {
              if (item[key]) {
                addValue(item[key]);
                break;
              }
            }
          }
        }
        if (results.length > 0) {
          return results;
        }
      } catch (_) {
        // Fall through to text/markdown parsing if not valid JSON.
      }
    }

    const lines = text.split(/\r?\n/);

    // 2. CSV with header row
    if (ext === "csv" && lines.length >= 2) {
      const header = parseCsvLine(lines[0]).map((h) => h.toLowerCase());
      const preferredCols =
        mode === "domain"
          ? ["domain", "root_domain", "url", "alamat", "final_url"]
          : ["url", "alamat", "final_url", "domain", "root_domain"];
      let colIdx = -1;
      for (const col of preferredCols) {
        const idx = header.indexOf(col);
        if (idx !== -1) {
          colIdx = idx;
          break;
        }
      }
      if (colIdx !== -1) {
        for (let i = 1; i < lines.length; i++) {
          const line = lines[i].trim();
          if (!line) continue;
          const cells = parseCsvLine(line);
          if (cells[colIdx]) {
            addValue(cells[colIdx]);
          }
        }
        return results;
      }
    }

    // 3. Markdown tables, bullet lists, hosts, AdGuard, or plain text lines
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line || line.startsWith("#") || line.startsWith("```") || line.startsWith("!")) {
        continue;
      }
      if (/^\|?[\s:-]+\|[\s|:-]*$/.test(line)) {
        continue;
      }

      if (line.startsWith("|") && line.endsWith("|")) {
        const cells = line
          .slice(1, -1)
          .split("|")
          .map((c) => cleanToken(c));
        const firstLower = (cells[0] || "").toLowerCase();
        if (HEADER_CELLS.has(firstLower)) {
          continue;
        }
        // In zudol-list.md table: col 0 is Alamat (URL), col 1 is Domain.
        if (mode === "domain" && cells[1] && extractHost(cells[1])) {
          addValue(cells[1]);
        } else if (cells[0]) {
          addValue(cells[0]);
        }
        continue;
      }

      const urlMatches = line.match(URL_RE);
      if (urlMatches && urlMatches.length > 0) {
        // Take the first URL on a bullet/log line (avoid picking discovered_from source URLs).
        addValue(urlMatches[0]);
        continue;
      }

      const token = cleanToken(line).split(/\s+/)[0];
      if (token) {
        addValue(line);
      }
    }

    return results;
  }

  return {
    parseSiteList,
    extractHost,
    formatEntry,
  };
});
