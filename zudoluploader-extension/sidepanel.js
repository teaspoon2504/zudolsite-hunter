(function () {
  const STORAGE_KEY = "zudol_uploader_state_v1";

  const el = {
    activeTabLabel: document.getElementById("activeTabLabel"),
    globalAlert: document.getElementById("globalAlert"),
    queueCountSummary: document.getElementById("queueCountSummary"),
    dropZone: document.getElementById("dropZone"),
    fileInput: document.getElementById("fileInput"),
    chooseFileBtn: document.getElementById("chooseFileBtn"),
    clearListBtn: document.getElementById("clearListBtn"),
    fileMeta: document.getElementById("fileMeta"),
    granUrl: document.getElementById("granUrl"),
    granDomain: document.getElementById("granDomain"),
    manualText: document.getElementById("manualText"),
    addManualBtn: document.getElementById("addManualBtn"),
    detectBtn: document.getElementById("detectBtn"),
    detectStatus: document.getElementById("detectStatus"),
    inputSelect: document.getElementById("inputSelect"),
    ctaSelect: document.getElementById("ctaSelect"),
    noteSelect: document.getElementById("noteSelect"),
    noteValue: document.getElementById("noteValue"),
    inputSelectorManual: document.getElementById("inputSelectorManual"),
    ctaSelectorManual: document.getElementById("ctaSelectorManual"),
    pickInputBtn: document.getElementById("pickInputBtn"),
    pickCtaBtn: document.getElementById("pickCtaBtn"),
    highlightInputBtn: document.getElementById("highlightInputBtn"),
    highlightCtaBtn: document.getElementById("highlightCtaBtn"),
    delayInput: document.getElementById("delayInput"),
    waitReloadCheck: document.getElementById("waitReloadCheck"),
    runStateBadge: document.getElementById("runStateBadge"),
    startBtn: document.getElementById("startBtn"),
    pauseBtn: document.getElementById("pauseBtn"),
    resumeBtn: document.getElementById("resumeBtn"),
    skipBtn: document.getElementById("skipBtn"),
    stopBtn: document.getElementById("stopBtn"),
    progressText: document.getElementById("progressText"),
    progressStats: document.getElementById("progressStats"),
    progressBar: document.getElementById("progressBar"),
    progressFill: document.getElementById("progressFill"),
    statPending: document.getElementById("statPending"),
    statDone: document.getElementById("statDone"),
    statFailed: document.getElementById("statFailed"),
    retryFailedBtn: document.getElementById("retryFailedBtn"),
    exportLogBtn: document.getElementById("exportLogBtn"),
    queueEmpty: document.getElementById("queueEmpty"),
    queueList: document.getElementById("queueList"),
  };

  const state = {
    items: [], // { value, status: pending|uploading|done|failed|skipped, note }
    filename: "",
    detectedInputs: [],
    detectedButtons: [],
    inputSelector: "",
    ctaSelector: "",
    noteSelector: "",
    noteText: "",
    runStatus: "idle", // idle | running | paused | done
    currentIndex: -1,
    skipRequested: false,
    stopRequested: false,
    activeTabId: null,
  };

  function hasChromeRuntime() {
    return typeof chrome !== "undefined" && Boolean(chrome.tabs && chrome.runtime);
  }

  function showBanner(kind, text) {
    if (!text) {
      el.globalAlert.hidden = true;
      el.globalAlert.textContent = "";
      el.globalAlert.className = "banner";
      return;
    }
    el.globalAlert.hidden = false;
    el.globalAlert.textContent = text;
    el.globalAlert.className = `banner is-${kind}`;
  }

  function getGranularity() {
    return el.granDomain.checked ? "domain" : "url";
  }

  function saveState() {
    if (!hasChromeRuntime() || !chrome.storage || !chrome.storage.local) return;
    chrome.storage.local.set({
      [STORAGE_KEY]: {
        items: state.items.slice(0, 2000),
        filename: state.filename,
        inputSelector: state.inputSelector,
        ctaSelector: state.ctaSelector,
        noteSelector: state.noteSelector,
        noteText: state.noteText,
        delay: Number(el.delayInput.value) || 2.5,
        waitReload: el.waitReloadCheck.checked,
      },
    });
  }

  async function restoreState() {
    if (!hasChromeRuntime() || !chrome.storage || !chrome.storage.local) return;
    const saved = await chrome.storage.local.get(STORAGE_KEY);
    const data = saved && saved[STORAGE_KEY];
    if (!data) return;
    if (Array.isArray(data.items)) {
      state.items = data.items.map((it) => ({
        value: String(it.value || ""),
        status: it.status === "uploading" ? "pending" : it.status || "pending",
        note: String(it.note || ""),
      }));
    }
    state.filename = data.filename || "";
    state.inputSelector = data.inputSelector || "";
    state.ctaSelector = data.ctaSelector || "";
    state.noteSelector = data.noteSelector || "";
    state.noteText = data.noteText || "";
    if (data.delay) el.delayInput.value = String(data.delay);
    if (typeof data.waitReload === "boolean") el.waitReloadCheck.checked = data.waitReload;
    el.inputSelectorManual.value = state.inputSelector;
    el.ctaSelectorManual.value = state.ctaSelector;
    el.noteValue.value = state.noteText;
    if (state.filename) {
      el.fileMeta.textContent = `File terakhir: ${state.filename} (${state.items.length} alamat).`;
    }
    renderAll();
  }

  async function getActiveTab() {
    if (!hasChromeRuntime()) return null;
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    const tab = tabs && tabs[0];
    if (!tab) return null;
    state.activeTabId = tab.id;
    return tab;
  }

  async function refreshActiveTabLabel() {
    if (!hasChromeRuntime()) {
      el.activeTabLabel.textContent = "Mode pratinjau lokal (bukan di dalam Chrome Extension)";
      return;
    }
    const tab = await getActiveTab();
    if (!tab || !tab.url) {
      el.activeTabLabel.textContent = "Tab aktif tidak tersedia";
      return;
    }
    if (!/^https?:\/\//i.test(tab.url)) {
      el.activeTabLabel.textContent = `Halaman sistem tidak dapat dipindai (${tab.url.slice(0, 40)})`;
      return;
    }
    try {
      const u = new URL(tab.url);
      el.activeTabLabel.textContent = `Tab aktif: ${u.hostname}${u.pathname}`;
    } catch (_) {
      el.activeTabLabel.textContent = `Tab aktif: ${tab.url}`;
    }
  }

  async function sendToActiveTab(message) {
    if (!hasChromeRuntime()) {
      return { ok: false, error: "Buka halaman ini sebagai Chrome Extension Side Panel untuk mengakses tab web." };
    }
    const tab = await getActiveTab();
    if (!tab || typeof tab.id !== "number") {
      return { ok: false, error: "Tidak ada tab browser yang aktif." };
    }
    if (!tab.url || !/^https?:\/\//i.test(tab.url)) {
      return {
        ok: false,
        error: "Halaman browser internal (seperti chrome://) tidak dapat dipindai. Buka situs website tujuan terlebih dahulu.",
      };
    }
    const ensured = await chrome.runtime.sendMessage({
      type: "ZUDOL_ENSURE_CONTENT",
      tabId: tab.id,
    });
    if (!ensured || !ensured.ok) {
      return { ok: false, error: (ensured && ensured.error) || "Gagal memuat skrip pendeteksi ke halaman." };
    }
    try {
      return await chrome.tabs.sendMessage(tab.id, message);
    } catch (err) {
      return {
        ok: false,
        error: err && err.message ? err.message : "Koneksi ke halaman terputus. Coba klik Pindai Halaman lagi.",
      };
    }
  }

  function populateSelect(selectEl, items, emptyLabel, currentSelector) {
    selectEl.innerHTML = "";
    const defOpt = document.createElement("option");
    defOpt.value = "";
    defOpt.textContent = items.length ? `Pilih dari ${items.length} kandidat terdeteksi` : emptyLabel;
    selectEl.appendChild(defOpt);

    for (const item of items) {
      const opt = document.createElement("option");
      opt.value = item.selector;
      opt.textContent = item.label;
      selectEl.appendChild(opt);
    }

    if (currentSelector) {
      const exists = items.some((i) => i.selector === currentSelector);
      if (!exists) {
        const customOpt = document.createElement("option");
        customOpt.value = currentSelector;
        customOpt.textContent = `Pilihan manual: ${currentSelector}`;
        selectEl.appendChild(customOpt);
      }
      selectEl.value = currentSelector;
    }
  }

  function syncButtonsState() {
    const hasItems = state.items.length > 0;
    const hasPending = state.items.some((i) => i.status === "pending");
    const hasFailed = state.items.some((i) => i.status === "failed");
    const hasSelectors = Boolean(state.inputSelector.trim() && state.ctaSelector.trim());
    const running = state.runStatus === "running";
    const paused = state.runStatus === "paused";

    el.clearListBtn.disabled = !hasItems || running;
    el.highlightInputBtn.disabled = !state.inputSelector.trim();
    el.highlightCtaBtn.disabled = !state.ctaSelector.trim();
    el.retryFailedBtn.disabled = !hasFailed || running;
    el.exportLogBtn.disabled = !hasItems;

    el.startBtn.hidden = running || paused;
    el.startBtn.disabled = !(hasPending && hasSelectors);

    el.pauseBtn.hidden = !running;
    el.resumeBtn.hidden = !paused;
    el.skipBtn.hidden = !(running || paused);
    el.stopBtn.hidden = !(running || paused);

    const badgeMap = {
      idle: ["Siap", "state-idle"],
      running: ["Berjalan", "state-running"],
      paused: ["Dijeda", "state-paused"],
      done: ["Selesai", "state-done"],
    };
    const [label, cls] = badgeMap[state.runStatus] || badgeMap.idle;
    el.runStateBadge.textContent = label;
    el.runStateBadge.className = `state-chip ${cls}`;
  }

  function renderQueue() {
    const total = state.items.length;
    el.queueCountSummary.textContent = `${total} item`;

    const doneCount = state.items.filter((i) => i.status === "done").length;
    const failedCount = state.items.filter((i) => i.status === "failed").length;
    const skippedCount = state.items.filter((i) => i.status === "skipped").length;
    const pendingCount = state.items.filter((i) => i.status === "pending" || i.status === "uploading").length;
    const processed = doneCount + failedCount + skippedCount;
    const pct = total > 0 ? Math.round((processed / total) * 100) : 0;

    if (el.statPending) el.statPending.textContent = String(pendingCount);
    if (el.statDone) el.statDone.textContent = String(doneCount);
    if (el.statFailed) el.statFailed.textContent = String(failedCount);

    el.progressText.textContent = `${processed} dari ${total} diproses`;
    el.progressStats.textContent = `Terkirim: ${doneCount} | Gagal: ${failedCount}`;
    el.progressBar.setAttribute("aria-valuenow", String(pct));
    el.progressFill.style.width = `${pct}%`;

    if (total === 0) {
      el.queueEmpty.hidden = false;
      el.queueList.hidden = true;
      el.queueList.innerHTML = "";
      return;
    }

    el.queueEmpty.hidden = true;
    el.queueList.hidden = false;
    el.queueList.innerHTML = "";

    const statusLabels = {
      pending: ["Menunggu", "st-pending"],
      uploading: ["Mengunggah", "st-uploading"],
      done: ["Terkirim", "st-done"],
      failed: ["Gagal", "st-failed"],
      skipped: ["Dilewati", "st-skipped"],
    };

    const fragment = document.createDocumentFragment();
    state.items.forEach((item, idx) => {
      const li = document.createElement("li");
      li.className = "queue-item" + (idx === state.currentIndex && state.runStatus === "running" ? " is-active" : "");

      const top = document.createElement("div");
      top.className = "queue-item-top";

      const urlSpan = document.createElement("span");
      urlSpan.className = "queue-url";
      urlSpan.textContent = `${idx + 1}. ${item.value}`;

      const [stText, stClass] = statusLabels[item.status] || statusLabels.pending;
      const chip = document.createElement("span");
      chip.className = `item-status ${stClass}`;
      chip.textContent = stText;

      top.appendChild(urlSpan);
      top.appendChild(chip);
      li.appendChild(top);

      if (item.note) {
        const noteP = document.createElement("p");
        noteP.className = "item-note";
        noteP.textContent = item.note;
        li.appendChild(noteP);
      }

      fragment.appendChild(li);
    });
    el.queueList.appendChild(fragment);
  }

  function renderAll() {
    renderQueue();
    syncButtonsState();
  }

  function importSites(rawText, filename, replaceExisting) {
    showBanner("", "");
    const parsed = window.ZudolParser.parseSiteList(rawText, filename, getGranularity());
    if (parsed.length === 0) {
      showBanner("error", `Tidak ditemukan alamat website yang valid pada ${filename || "masukan"}.`);
      return;
    }

    if (replaceExisting) {
      state.items = parsed.map((v) => ({ value: v, status: "pending", note: "" }));
      state.filename = filename || "daftar-manual";
    } else {
      const existing = new Set(state.items.map((i) => i.value));
      for (const v of parsed) {
        if (!existing.has(v)) {
          existing.add(v);
          state.items.push({ value: v, status: "pending", note: "" });
        }
      }
      if (!state.filename) state.filename = filename || "daftar-manual";
    }

    state.runStatus = "idle";
    state.currentIndex = -1;
    el.fileMeta.textContent = `Dimuat ${parsed.length} alamat unik dari ${filename || "masukan manual"}.`;
    saveState();
    renderAll();
  }

  function handleFileObject(file) {
    if (!file) return;
    el.fileMeta.textContent = `Membaca file ${file.name}...`;
    const reader = new FileReader();
    reader.onload = () => {
      importSites(String(reader.result || ""), file.name, true);
    };
    reader.onerror = () => {
      el.fileMeta.textContent = "Gagal membaca file.";
      showBanner("error", "File tidak dapat dibaca. Pastikan file berformat teks (.md, .csv, .json, atau .txt).");
    };
    reader.readAsText(file, "utf-8");
  }

  async function runAutoDetect() {
    showBanner("", "");
    el.detectBtn.disabled = true;
    el.detectStatus.textContent = "Memindai field input dan tombol CTA di halaman aktif...";

    const resp = await sendToActiveTab({ type: "ZUDOL_DETECT_ELEMENTS" });
    el.detectBtn.disabled = false;

    if (!resp || !resp.ok) {
      el.detectStatus.textContent = "Pemindaian gagal.";
      showBanner("error", (resp && resp.error) || "Gagal mendeteksi elemen pada halaman aktif.");
      return;
    }

    state.detectedInputs = resp.inputs || [];
    state.detectedButtons = resp.buttons || [];

    if (state.detectedInputs.length > 0) {
      state.inputSelector = state.detectedInputs[0].selector;
      el.inputSelectorManual.value = state.inputSelector;
    }
    if (state.detectedButtons.length > 0) {
      state.ctaSelector = state.detectedButtons[0].selector;
      el.ctaSelectorManual.value = state.ctaSelector;
    }

    populateSelect(el.inputSelect, state.detectedInputs, "Tidak ada field input terdeteksi", state.inputSelector);
    populateSelect(el.ctaSelect, state.detectedButtons, "Tidak ada tombol CTA terdeteksi", state.ctaSelector);
    populateSelect(el.noteSelect, state.detectedInputs, "Tidak digunakan", state.noteSelector);

    el.detectStatus.textContent =
      `Terdeteksi ${state.detectedInputs.length} field input dan ${state.detectedButtons.length} tombol CTA.`;
    if (state.detectedInputs.length === 0 || state.detectedButtons.length === 0) {
      showBanner(
        "warn",
        "Sebagian elemen belum terdeteksi otomatis. Gunakan tombol Pilih di Halaman untuk menunjuk langsung elemen pada website."
      );
    }
    saveState();
    syncButtonsState();
  }

  async function startPicker(targetKind) {
    showBanner("", "");
    const label = targetKind === "input" ? "field input alamat" : "tombol CTA";
    el.detectStatus.textContent = `Arahkan kursor dan klik ${label} di halaman web (tekan Escape untuk batal)...`;
    const resp = await sendToActiveTab({ type: "ZUDOL_START_PICKER", targetKind });
    if (!resp || !resp.ok) {
      showBanner("error", (resp && resp.error) || "Mode pilih elemen tidak dapat dijalankan pada tab ini.");
    }
  }

  async function highlightElement(selector) {
    if (!selector) return;
    const resp = await sendToActiveTab({ type: "ZUDOL_HIGHLIGHT", selector });
    if (!resp || !resp.ok) {
      showBanner("warn", (resp && resp.error) || "Elemen dengan selector tersebut tidak ditemukan di halaman saat ini.");
    }
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  async function waitWhilePaused() {
    while (state.runStatus === "paused" && !state.stopRequested && !state.skipRequested) {
      await sleep(200);
    }
  }

  async function runUploadLoop() {
    if (state.runStatus === "running") return;
    showBanner("", "");
    state.runStatus = "running";
    state.stopRequested = false;
    state.skipRequested = false;
    renderAll();

    const delayMs = Math.max(500, Math.round((Number(el.delayInput.value) || 2.5) * 1000));
    const waitReload = el.waitReloadCheck.checked;

    for (let i = 0; i < state.items.length; i++) {
      if (state.stopRequested) break;
      const item = state.items[i];
      if (item.status !== "pending") continue;

      state.currentIndex = i;
      item.status = "uploading";
      item.note = "";
      renderAll();

      // Pause automatically if a CAPTCHA challenge is present on the page.
      const captchaCheck = await sendToActiveTab({ type: "ZUDOL_CHECK_CAPTCHA" });
      if (captchaCheck && captchaCheck.hasCaptcha) {
        item.status = "pending";
        state.runStatus = "paused";
        showBanner(
          "warn",
          "CAPTCHA terdeteksi pada halaman. Selesaikan CAPTCHA secara manual di browser, lalu klik Lanjutkan."
        );
        renderAll();
        await waitWhilePaused();
        if (state.stopRequested) break;
        if (state.skipRequested) {
          state.skipRequested = false;
          item.status = "skipped";
          item.note = "Dilewati oleh pengguna";
          saveState();
          renderAll();
          continue;
        }
        item.status = "uploading";
        showBanner("", "");
        renderAll();
      }

      const execResp = await sendToActiveTab({
        type: "ZUDOL_FILL_AND_SUBMIT",
        inputSelector: state.inputSelector.trim(),
        ctaSelector: state.ctaSelector.trim(),
        noteSelector: state.noteSelector.trim(),
        noteText: state.noteText,
        value: item.value,
      });

      if (execResp && execResp.ok) {
        item.status = "done";
        item.note = "";
      } else {
        item.status = "failed";
        item.note = (execResp && execResp.error) || "Gagal mengisi input atau mengeklik tombol CTA.";
      }

      saveState();
      renderAll();

      if (waitReload && hasChromeRuntime() && state.activeTabId !== null && item.status === "done") {
        await chrome.runtime.sendMessage({
          type: "ZUDOL_WAIT_NAV",
          tabId: state.activeTabId,
          timeoutMs: Math.max(delayMs, 3000),
        });
      }

      // Respect configured delay between uploads while remaining responsive to pause/stop.
      const stepEnd = Date.now() + delayMs;
      while (Date.now() < stepEnd) {
        if (state.stopRequested) break;
        if (state.runStatus === "paused") {
          await waitWhilePaused();
          break;
        }
        await sleep(150);
      }

      if (state.skipRequested) {
        state.skipRequested = false;
      }
    }

    if (state.stopRequested) {
      state.items.forEach((it) => {
        if (it.status === "uploading") it.status = "pending";
      });
      state.runStatus = "idle";
      showBanner("warn", "Otomasi upload dihentikan. Item yang belum diproses tetap berada di antrean.");
    } else {
      state.runStatus = "done";
      const doneCount = state.items.filter((x) => x.status === "done").length;
      const failCount = state.items.filter((x) => x.status === "failed").length;
      showBanner("ok", `Upload selesai. Terkirim: ${doneCount}, Gagal: ${failCount}.`);
    }

    state.currentIndex = -1;
    saveState();
    renderAll();
  }

  function exportLogMarkdown() {
    const now = new Date().toISOString();
    const done = state.items.filter((i) => i.status === "done").length;
    const failed = state.items.filter((i) => i.status === "failed").length;
    const lines = [
      "# Log Upload Zudol List Uploader",
      "",
      `Waktu ekspor: ${now}`,
      `Total item: ${state.items.length}`,
      `Terkirim: ${done}`,
      `Gagal: ${failed}`,
      "",
      "| No | Alamat | Status | Catatan |",
      "|---|---|---|---|",
    ];
    state.items.forEach((it, idx) => {
      const safeVal = it.value.replace(/\|/g, "\\|");
      const safeNote = (it.note || "-").replace(/\|/g, "\\|");
      lines.push(`| ${idx + 1} | \`${safeVal}\` | \`${it.status}\` | ${safeNote} |`);
    });

    const blob = new Blob([lines.join("\n") + "\n"], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "zudol-upload-log.md";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // Listen for picker selection messages coming back from content.js
  if (hasChromeRuntime()) {
    chrome.runtime.onMessage.addListener((msg) => {
      if (!msg || msg.type !== "ZUDOL_ELEMENT_PICKED") return;
      if (msg.cancelled) {
        el.detectStatus.textContent = "Pemilihan elemen dibatalkan.";
        return;
      }
      if (msg.targetKind === "input") {
        state.inputSelector = msg.selector;
        el.inputSelectorManual.value = msg.selector;
        populateSelect(el.inputSelect, state.detectedInputs, "Pilihan manual", msg.selector);
        el.detectStatus.textContent = `Field input dipilih: ${msg.label}`;
      } else if (msg.targetKind === "cta") {
        state.ctaSelector = msg.selector;
        el.ctaSelectorManual.value = msg.selector;
        populateSelect(el.ctaSelect, state.detectedButtons, "Pilihan manual", msg.selector);
        el.detectStatus.textContent = `Tombol CTA dipilih: ${msg.label}`;
      }
      saveState();
      syncButtonsState();
    });

    chrome.tabs.onActivated.addListener(refreshActiveTabLabel);
    chrome.tabs.onUpdated.addListener((_id, info) => {
      if (info.status === "complete") refreshActiveTabLabel();
    });
  }

  // Event bindings
  el.chooseFileBtn.addEventListener("click", () => el.fileInput.click());
  el.fileInput.addEventListener("change", (e) => {
    const file = e.target.files && e.target.files[0];
    if (file) handleFileObject(file);
    el.fileInput.value = "";
  });

  el.dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    el.dropZone.classList.add("is-dragover");
  });
  el.dropZone.addEventListener("dragleave", () => {
    el.dropZone.classList.remove("is-dragover");
  });
  el.dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    el.dropZone.classList.remove("is-dragover");
    const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (file) handleFileObject(file);
  });

  el.addManualBtn.addEventListener("click", () => {
    const txt = el.manualText.value.trim();
    if (!txt) {
      showBanner("warn", "Masukkan minimal satu alamat website sebelum menambahkan.");
      return;
    }
    importSites(txt, "input-manual.md", false);
    el.manualText.value = "";
  });

  el.clearListBtn.addEventListener("click", () => {
    state.items = [];
    state.filename = "";
    state.runStatus = "idle";
    state.currentIndex = -1;
    el.fileMeta.textContent = "Daftar dikosongkan.";
    showBanner("", "");
    saveState();
    renderAll();
  });

  el.detectBtn.addEventListener("click", runAutoDetect);
  el.pickInputBtn.addEventListener("click", () => startPicker("input"));
  el.pickCtaBtn.addEventListener("click", () => startPicker("cta"));
  el.highlightInputBtn.addEventListener("click", () => highlightElement(state.inputSelector));
  el.highlightCtaBtn.addEventListener("click", () => highlightElement(state.ctaSelector));

  el.inputSelect.addEventListener("change", () => {
    state.inputSelector = el.inputSelect.value;
    el.inputSelectorManual.value = state.inputSelector;
    saveState();
    syncButtonsState();
  });
  el.ctaSelect.addEventListener("change", () => {
    state.ctaSelector = el.ctaSelect.value;
    el.ctaSelectorManual.value = state.ctaSelector;
    saveState();
    syncButtonsState();
  });
  el.noteSelect.addEventListener("change", () => {
    state.noteSelector = el.noteSelect.value;
    saveState();
  });
  el.noteValue.addEventListener("input", () => {
    state.noteText = el.noteValue.value;
    saveState();
  });

  el.inputSelectorManual.addEventListener("input", () => {
    state.inputSelector = el.inputSelectorManual.value.trim();
    saveState();
    syncButtonsState();
  });
  el.ctaSelectorManual.addEventListener("input", () => {
    state.ctaSelector = el.ctaSelectorManual.value.trim();
    saveState();
    syncButtonsState();
  });

  el.startBtn.addEventListener("click", runUploadLoop);
  el.pauseBtn.addEventListener("click", () => {
    if (state.runStatus === "running") {
      state.runStatus = "paused";
      showBanner("warn", "Otomasi dijeda. Klik Lanjutkan untuk meneruskan antrean.");
      syncButtonsState();
    }
  });
  el.resumeBtn.addEventListener("click", () => {
    if (state.runStatus === "paused") {
      state.runStatus = "running";
      showBanner("", "");
      syncButtonsState();
    }
  });
  el.skipBtn.addEventListener("click", () => {
    state.skipRequested = true;
    if (state.runStatus === "paused") {
      state.runStatus = "running";
      syncButtonsState();
    }
  });
  el.stopBtn.addEventListener("click", () => {
    state.stopRequested = true;
    if (state.runStatus === "paused") {
      state.runStatus = "running";
    }
  });

  el.retryFailedBtn.addEventListener("click", () => {
    state.items.forEach((it) => {
      if (it.status === "failed") {
        it.status = "pending";
        it.note = "";
      }
    });
    state.runStatus = "idle";
    saveState();
    renderAll();
  });

  el.exportLogBtn.addEventListener("click", exportLogMarkdown);

  // Initialize
  refreshActiveTabLabel();
  restoreState();
  renderAll();
})();
