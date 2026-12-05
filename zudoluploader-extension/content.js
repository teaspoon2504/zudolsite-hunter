(function () {
  if (window.__ZUDOL_UPLOADER_LOADED__) {
    return;
  }
  window.__ZUDOL_UPLOADER_LOADED__ = true;

  const INPUT_HINT_RE =
    /(url|link|situs|website|domain|alamat|tautan|konten|lapor|site|web|host|target)/i;
  const CTA_HINT_RE =
    /(submit|kirim|lapor|laporkan|upload|unggah|tambah|add|simpan|save|cek|periksa|send|post|report|lanjut|masukkan)/i;

  let pickerActive = false;
  let pickerTargetKind = "input";
  let pickerOverlay = null;
  let pickerBadge = null;
  let lastHovered = null;

  function isVisible(el) {
    if (!el || !(el instanceof Element)) return false;
    const style = window.getComputedStyle(el);
    if (
      style.display === "none" ||
      style.visibility === "hidden" ||
      parseFloat(style.opacity) === 0
    ) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function getAssociatedLabelText(el) {
    const parts = [];
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl) parts.push(lbl.textContent.trim());
    }
    const parentLabel = el.closest("label");
    if (parentLabel) parts.push(parentLabel.textContent.trim());
    if (el.getAttribute("aria-label")) parts.push(el.getAttribute("aria-label").trim());
    if (el.getAttribute("placeholder")) parts.push(el.getAttribute("placeholder").trim());
    if (el.getAttribute("name")) parts.push(el.getAttribute("name").trim());
    return parts.filter(Boolean).join(" ").replace(/\s+/g, " ").trim();
  }

  function describeElement(el) {
    const tag = el.tagName.toLowerCase();
    const text =
      (el.value && (tag === "input" && (el.type === "submit" || el.type === "button"))
        ? el.value
        : el.textContent || "")
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 40);
    const labelText = getAssociatedLabelText(el).slice(0, 48);
    const idPart = el.id ? `#${el.id}` : "";
    const namePart = el.getAttribute("name") ? `[name="${el.getAttribute("name")}"]` : "";
    const hint = labelText || text || idPart || namePart || tag;
    return `${hint} (${tag}${idPart || namePart})`;
  }

  function isUniqueSelector(sel) {
    try {
      return document.querySelectorAll(sel).length === 1;
    } catch (_) {
      return false;
    }
  }

  function buildStableSelector(el) {
    if (!el || !(el instanceof Element)) return "";
    const tag = el.tagName.toLowerCase();

    if (el.id) {
      const byId = `#${CSS.escape(el.id)}`;
      if (isUniqueSelector(byId)) return byId;
    }

    for (const attr of ["data-testid", "data-cy", "data-test", "name", "aria-label"]) {
      const val = el.getAttribute(attr);
      if (val) {
        const byAttr = `${tag}[${attr}="${CSS.escape(val)}"]`;
        if (isUniqueSelector(byAttr)) return byAttr;
      }
    }

    if (tag === "input" && el.getAttribute("placeholder")) {
      const byPh = `input[placeholder="${CSS.escape(el.getAttribute("placeholder"))}"]`;
      if (isUniqueSelector(byPh)) return byPh;
    }

    const segments = [];
    let current = el;
    while (current && current.nodeType === Node.ELEMENT_NODE && current !== document.body) {
      const cTag = current.tagName.toLowerCase();
      if (current.id) {
        segments.unshift(`#${CSS.escape(current.id)}`);
        break;
      }
      const parent = current.parentElement;
      if (!parent) {
        segments.unshift(cTag);
        break;
      }
      const siblings = Array.from(parent.children).filter(
        (child) => child.tagName === current.tagName
      );
      if (siblings.length > 1) {
        const idx = siblings.indexOf(current) + 1;
        segments.unshift(`${cTag}:nth-of-type(${idx})`);
      } else {
        segments.unshift(cTag);
      }
      current = parent;
    }
    return segments.join(" > ");
  }

  function detectFormElements() {
    const inputNodes = Array.from(
      document.querySelectorAll(
        'input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]):not([type="submit"]):not([type="button"]):not([type="reset"]):not([type="file"]):not([type="image"]), textarea, [contenteditable="true"]'
      )
    ).filter((n) => isVisible(n) && !n.disabled && !n.readOnly);

    const inputs = inputNodes
      .map((node) => {
        let score = 10;
        const meta = `${getAssociatedLabelText(node)} ${node.id || ""} ${node.className || ""}`;
        if (node.tagName.toLowerCase() === "input" && node.type === "url") score += 40;
        if (INPUT_HINT_RE.test(meta)) score += 35;
        if (node.closest("form")) score += 15;
        if (node.tagName.toLowerCase() === "textarea") score += 5;
        return {
          node,
          selector: buildStableSelector(node),
          label: describeElement(node),
          score,
        };
      })
      .sort((a, b) => b.score - a.score);

    const topInputForm = inputs.length > 0 ? inputs[0].node.closest("form") : null;

    const btnNodes = Array.from(
      document.querySelectorAll(
        'button, input[type="submit"], input[type="button"], [role="button"], a[class*="btn"], a[class*="button"]'
      )
    ).filter((n) => isVisible(n));

    const buttons = btnNodes
      .map((node) => {
        let score = 10;
        const text = (
          node.tagName.toLowerCase() === "input" ? node.value : node.textContent || ""
        ).trim();
        const meta = `${text} ${node.getAttribute("aria-label") || ""} ${node.id || ""} ${node.className || ""}`;
        if (node.type === "submit") score += 35;
        if (CTA_HINT_RE.test(meta)) score += 35;
        if (topInputForm && node.closest("form") === topInputForm) score += 25;
        else if (node.closest("form")) score += 10;
        return {
          selector: buildStableSelector(node),
          label: describeElement(node),
          score,
        };
      })
      .sort((a, b) => b.score - a.score);

    return {
      ok: true,
      inputs: inputs.map(({ selector, label, score }) => ({ selector, label, score })),
      buttons: buttons.map(({ selector, label, score }) => ({ selector, label, score })),
    };
  }

  function highlightElement(selector) {
    let target = null;
    try {
      target = document.querySelector(selector);
    } catch (_) {
      return { ok: false, error: "Format CSS selector tidak valid." };
    }
    if (!target) {
      return { ok: false, error: "Elemen tidak ditemukan di halaman saat ini." };
    }
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    target.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" });

    const prevOutline = target.style.outline;
    const prevOffset = target.style.outlineOffset;
    target.style.outline = "3px solid #032D30";
    target.style.outlineOffset = "2px";
    setTimeout(() => {
      target.style.outline = prevOutline;
      target.style.outlineOffset = prevOffset;
    }, 1800);
    return { ok: true };
  }

  function cleanupPicker() {
    pickerActive = false;
    lastHovered = null;
    document.removeEventListener("mousemove", onPickerMove, true);
    document.removeEventListener("click", onPickerClick, true);
    document.removeEventListener("keydown", onPickerKeydown, true);
    if (pickerOverlay) {
      pickerOverlay.remove();
      pickerOverlay = null;
    }
    if (pickerBadge) {
      pickerBadge.remove();
      pickerBadge = null;
    }
  }

  function onPickerMove(e) {
    if (!pickerActive) return;
    const target = e.target;
    if (!target || target === pickerOverlay || target === pickerBadge) return;
    lastHovered = target;
    const rect = target.getBoundingClientRect();
    if (pickerOverlay) {
      pickerOverlay.style.left = `${rect.left}px`;
      pickerOverlay.style.top = `${rect.top}px`;
      pickerOverlay.style.width = `${rect.width}px`;
      pickerOverlay.style.height = `${rect.height}px`;
    }
    if (pickerBadge) {
      pickerBadge.textContent =
        (pickerTargetKind === "input" ? "Pilih Input: " : "Pilih Tombol: ") +
        describeElement(target);
      pickerBadge.style.left = `${Math.max(8, rect.left)}px`;
      pickerBadge.style.top = `${Math.max(8, rect.top - 28)}px`;
    }
  }

  function onPickerClick(e) {
    if (!pickerActive) return;
    e.preventDefault();
    e.stopPropagation();
    const chosen = lastHovered || e.target;
    const selector = buildStableSelector(chosen);
    const label = describeElement(chosen);
    const kind = pickerTargetKind;
    cleanupPicker();
    chrome.runtime.sendMessage({
      type: "ZUDOL_ELEMENT_PICKED",
      targetKind: kind,
      selector,
      label,
      cancelled: false,
    });
  }

  function onPickerKeydown(e) {
    if (!pickerActive) return;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      const kind = pickerTargetKind;
      cleanupPicker();
      chrome.runtime.sendMessage({
        type: "ZUDOL_ELEMENT_PICKED",
        targetKind: kind,
        cancelled: true,
      });
    }
  }

  function startPicker(targetKind) {
    cleanupPicker();
    pickerActive = true;
    pickerTargetKind = targetKind === "cta" ? "cta" : "input";

    pickerOverlay = document.createElement("div");
    pickerOverlay.style.cssText =
      "position:fixed;pointer-events:none;z-index:2147483646;border:3px solid #032D30;box-shadow:0 0 0 2px #38E8F5;background:rgba(56,232,245,0.18);border-radius:8px;";
    document.documentElement.appendChild(pickerOverlay);

    pickerBadge = document.createElement("div");
    pickerBadge.style.cssText =
      "position:fixed;pointer-events:none;z-index:2147483647;background:#032D30;color:#38E8F5;font:700 12px/1.3 'DM Sans',-apple-system,BlinkMacSystemFont,sans-serif;padding:5px 10px;border-radius:8px;max-width:320px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;";
    pickerBadge.textContent = "Arahkan kursor dan klik elemen target (Esc untuk batal)";
    pickerBadge.style.left = "12px";
    pickerBadge.style.top = "12px";
    document.documentElement.appendChild(pickerBadge);

    document.addEventListener("mousemove", onPickerMove, true);
    document.addEventListener("click", onPickerClick, true);
    document.addEventListener("keydown", onPickerKeydown, true);
    return { ok: true };
  }

  function detectCaptcha() {
    const captchaSelectors = [
      'iframe[src*="recaptcha"]',
      'iframe[src*="hcaptcha"]',
      'iframe[src*="challenges.cloudflare.com"]',
      ".g-recaptcha",
      ".h-captcha",
      ".cf-turnstile",
      '[data-sitekey][class*="captcha"]',
    ];
    for (const sel of captchaSelectors) {
      const node = document.querySelector(sel);
      if (node && isVisible(node)) {
        return { ok: true, hasCaptcha: true, reason: sel };
      }
    }
    return { ok: true, hasCaptcha: false };
  }

  function setNativeInputValue(el, value) {
    el.focus();
    if (el.isContentEditable) {
      el.textContent = value;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return;
    }

    const proto =
      el.tagName.toLowerCase() === "textarea"
        ? window.HTMLTextAreaElement.prototype
        : window.HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
    if (descriptor && typeof descriptor.set === "function") {
      descriptor.set.call(el, value);
    } else {
      el.value = value;
    }

    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
  }

  async function fillAndSubmit(payload) {
    let inputEl = null;
    let ctaEl = null;
    try {
      inputEl = document.querySelector(payload.inputSelector);
      ctaEl = document.querySelector(payload.ctaSelector);
    } catch (_) {
      return { ok: false, error: "CSS selector input atau tombol CTA tidak valid." };
    }

    if (!inputEl) {
      return { ok: false, error: "Field input tidak ditemukan pada halaman." };
    }
    if (!ctaEl) {
      return { ok: false, error: "Tombol CTA tidak ditemukan pada halaman." };
    }
    if (inputEl.disabled) {
      return { ok: false, error: "Field input sedang nonaktif (disabled)." };
    }

    setNativeInputValue(inputEl, String(payload.value || ""));

    if (payload.noteSelector && payload.noteText) {
      try {
        const noteEl = document.querySelector(payload.noteSelector);
        if (noteEl && !noteEl.disabled) {
          setNativeInputValue(noteEl, String(payload.noteText));
        }
      } catch (_) {
        // Optional note field failure does not block main URL submission.
      }
    }

    // Brief tick so React/Vue validation enables the submit button after input events.
    await new Promise((r) => setTimeout(r, 120));

    if (ctaEl.disabled || ctaEl.getAttribute("aria-disabled") === "true") {
      return { ok: false, error: "Tombol CTA dalam kondisi nonaktif (disabled) setelah input diisi." };
    }

    ctaEl.click();
    return { ok: true };
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || typeof msg !== "object") return false;

    if (msg.type === "ZUDOL_PING") {
      sendResponse({ ok: true });
      return false;
    }
    if (msg.type === "ZUDOL_DETECT_ELEMENTS") {
      sendResponse(detectFormElements());
      return false;
    }
    if (msg.type === "ZUDOL_START_PICKER") {
      sendResponse(startPicker(msg.targetKind));
      return false;
    }
    if (msg.type === "ZUDOL_HIGHLIGHT") {
      sendResponse(highlightElement(msg.selector));
      return false;
    }
    if (msg.type === "ZUDOL_CHECK_CAPTCHA") {
      sendResponse(detectCaptcha());
      return false;
    }
    if (msg.type === "ZUDOL_FILL_AND_SUBMIT") {
      fillAndSubmit(msg).then(sendResponse);
      return true;
    }

    return false;
  });
})();
