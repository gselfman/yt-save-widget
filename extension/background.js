const HOST_NAME = "com.ytsave.widget";
const DEFAULTS = { quality: "highest", format: "mp4" };

let nativePort = null;
let activeTabId = null;
let downloadInFlight = false;
let keepAliveTimer = null;

function setDownloadState(state) {
  chrome.storage.session.set({ downloadState: state });
}

function startKeepAlive() {
  stopKeepAlive();
  keepAliveTimer = setInterval(() => {
    chrome.runtime.getPlatformInfo(() => {});
  }, 20000);
}

function stopKeepAlive() {
  if (keepAliveTimer) {
    clearInterval(keepAliveTimer);
    keepAliveTimer = null;
  }
}

function notifyTab(tabId, payload) {
  setDownloadState(payload);
  if (tabId == null) return;
  chrome.tabs.sendMessage(tabId, payload).catch(() => {});
}

function disconnectNative(reason) {
  if (nativePort) {
    try {
      nativePort.disconnect();
    } catch (_err) {
      /* already closed */
    }
  }
  nativePort = null;
  if (downloadInFlight) {
    downloadInFlight = false;
      notifyTab(activeTabId, {
        type: "download-error",
        message: reason || "Связь с локальным помощником прервалась.",
        ts: Date.now(),
      });
  }
}

function ensurePort() {
  if (nativePort) return nativePort;
  nativePort = chrome.runtime.connectNative(HOST_NAME);
  nativePort.onMessage.addListener((message) => {
    if (!message || typeof message !== "object") return;
    if (message.type === "progress") {
      notifyTab(activeTabId, { ...message, type: "download-progress", ts: Date.now() });
      return;
    }
    if (message.type === "done") {
      downloadInFlight = false;
      stopKeepAlive();
      notifyTab(activeTabId, { ...message, type: "download-done", ts: Date.now() });
      return;
    }
    if (message.type === "error") {
      downloadInFlight = false;
      stopKeepAlive();
      notifyTab(activeTabId, {
        type: "download-error",
        message: message.message || "Не удалось скачать ролик.",
        ts: Date.now(),
      });
    }
  });
  nativePort.onDisconnect.addListener(() => {
    const err = chrome.runtime.lastError && chrome.runtime.lastError.message;
    nativePort = null;
    if (downloadInFlight) {
      downloadInFlight = false;
      stopKeepAlive();
      notifyTab(activeTabId, {
        type: "download-error",
        message:
          err && /not found|not registered|forbidden/i.test(err)
            ? "Локальный помощник не установлен. Запустите установщик: scripts/install-macos.sh на Mac или scripts/install-windows.bat на Windows."
            : "Связь с локальным помощником прервалась.",
        ts: Date.now(),
      });
    }
  });
  return nativePort;
}

function pingHost() {
  return new Promise((resolve) => {
    let port;
    try {
      port = chrome.runtime.connectNative(HOST_NAME);
    } catch (err) {
      resolve({
        ready: false,
        message: "Локальный помощник не установлен. Запустите установщик: scripts/install-macos.sh на Mac или scripts/install-windows.bat на Windows.",
      });
      return;
    }
    const timer = setTimeout(() => {
      try {
        port.disconnect();
      } catch (_err) {
        /* ignore */
      }
      resolve({ ready: false, message: "Помощник не ответил." });
    }, 4000);
    port.onMessage.addListener((message) => {
      clearTimeout(timer);
      try {
        port.disconnect();
      } catch (_err) {
        /* ignore */
      }
      if (message && message.type === "pong") {
        resolve({
          ready: Boolean(message.ready),
          message: message.ready
            ? "Локальный помощник готов."
            : "Помощник найден, но не хватает yt-dlp, FFmpeg или Node.js.",
          details: message,
        });
      } else {
        resolve({ ready: false, message: "Неожиданный ответ помощника." });
      }
    });
    port.onDisconnect.addListener(() => {
      clearTimeout(timer);
      const err = chrome.runtime.lastError && chrome.runtime.lastError.message;
      resolve({
        ready: false,
        message:
          err && /not found|not registered|forbidden/i.test(err)
            ? "Локальный помощник не установлен. Запустите установщик: scripts/install-macos.sh на Mac или scripts/install-windows.bat на Windows."
            : err || "Не удалось подключиться к помощнику.",
      });
    });
    port.postMessage({ type: "ping" });
  });
}

async function getSettings() {
  const stored = await chrome.storage.local.get(DEFAULTS);
  return {
    quality: stored.quality || DEFAULTS.quality,
    format: stored.format || DEFAULTS.format,
  };
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.storage.local.get(DEFAULTS, (stored) => {
    chrome.storage.local.set({
      quality: stored.quality || DEFAULTS.quality,
      format: stored.format || DEFAULTS.format,
    });
  });
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message !== "object") return;

  if (message.type === "get-settings") {
    getSettings().then(sendResponse);
    return true;
  }

  if (message.type === "get-download-state") {
    chrome.storage.session.get({ downloadState: null }, (stored) => {
      sendResponse(stored.downloadState);
    });
    return true;
  }

  if (message.type === "save-settings") {
    const next = {
      quality: ["highest", "normal", "low"].includes(message.quality)
        ? message.quality
        : DEFAULTS.quality,
      format: message.format === "mp3" ? "mp3" : "mp4",
    };
    chrome.storage.local.set(next, () => sendResponse(next));
    return true;
  }

  if (message.type === "ping-host") {
    pingHost().then(sendResponse);
    return true;
  }

  if (message.type === "start-download") {
    if (downloadInFlight) {
      sendResponse({ ok: false, message: "Дождитесь окончания текущего скачивания." });
      return;
    }
    const tabId = sender.tab && sender.tab.id;
    getSettings().then((settings) => {
      try {
        const port = ensurePort();
        downloadInFlight = true;
        activeTabId = tabId;
        startKeepAlive();
        notifyTab(tabId, {
          type: "download-progress",
          stage: "preparing",
          percent: 1,
          message: "Подготовка",
          url: message.url,
          ts: Date.now(),
        });
        port.postMessage({
          type: "download",
          url: message.url,
          quality: settings.quality,
          format: settings.format,
        });
        sendResponse({ ok: true });
      } catch (err) {
        downloadInFlight = false;
        sendResponse({
          ok: false,
          message: "Локальный помощник не установлен. Запустите установщик: scripts/install-macos.sh на Mac или scripts/install-windows.bat на Windows.",
        });
      }
    });
    return true;
  }
});
