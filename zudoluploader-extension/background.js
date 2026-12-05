chrome.runtime.onInstalled.addListener(() => {
  if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
    chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  }
});

chrome.action.onClicked.addListener(async (tab) => {
  if (!tab || typeof tab.id !== "number") {
    return;
  }
  try {
    await chrome.sidePanel.open({ tabId: tab.id });
  } catch (_) {
    // Fallback handled by openPanelOnActionClick behavior.
  }
});

async function ensureContentScript(tabId) {
  try {
    const ping = await chrome.tabs.sendMessage(tabId, { type: "ZUDOL_PING" });
    if (ping && ping.ok) {
      return { ok: true };
    }
  } catch (_) {
    // Content script not injected yet on this tab.
  }
  try {
    await chrome.scripting.executeScript({
      target: { tabId },
      files: ["content.js"],
    });
    return { ok: true };
  } catch (err) {
    return {
      ok: false,
      error: err && err.message ? err.message : "Gagal menyuntikkan skrip ke tab aktif.",
    };
  }
}

function waitForTabReloadOrIdle(tabId, timeoutMs) {
  return new Promise((resolve) => {
    let sawLoading = false;
    let settled = false;

    const finish = (reason) => {
      if (settled) return;
      settled = true;
      chrome.tabs.onUpdated.removeListener(onUpdated);
      clearTimeout(timer);
      resolve({ ok: true, reason, reloaded: sawLoading });
    };

    const onUpdated = (updatedTabId, info) => {
      if (updatedTabId !== tabId) return;
      if (info.status === "loading") {
        sawLoading = true;
      } else if (info.status === "complete" && sawLoading) {
        finish("reloaded");
      }
    };

    chrome.tabs.onUpdated.addListener(onUpdated);
    const timer = setTimeout(() => finish("timeout_or_spa"), timeoutMs);
  });
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || typeof msg !== "object") {
    return false;
  }

  if (msg.type === "ZUDOL_ENSURE_CONTENT") {
    ensureContentScript(msg.tabId).then(sendResponse);
    return true;
  }

  if (msg.type === "ZUDOL_WAIT_NAV") {
    waitForTabReloadOrIdle(msg.tabId, msg.timeoutMs || 3500).then(sendResponse);
    return true;
  }

  return false;
});
