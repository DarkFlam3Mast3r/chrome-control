import { forgetOtherOrigin, pendingKey, taskKey } from "./commands.mjs";
import { createSession } from "./session.mjs";
import { releaseTemporaryTab, trackTabChange } from "./targets.mjs";
import { accessSettings, hostPattern, sharedSites, siteKey } from "./sites.mjs";

let port;
let ready = false;
let detail = "";
let connecting;
const session = createSession(chrome);

function state() {
  return { ready, detail };
}

function connect() {
  if (port) return connecting || Promise.resolve(state());
  detail = "";
  let finish;
  connecting = new Promise(resolve => { finish = resolve; });
  const attempt = connecting;
  try {
    const current = chrome.runtime.connectNative("local.codex.chrome_control");
    port = current;
    current.onMessage.addListener(async message => {
      if (message.type === "ready") {
        ready = true;
        finish(state());
        return;
      }
      if (message.type === "error") {
        detail = message.error;
        finish(state());
        return;
      }
      if (!ready || typeof message.id !== "string" || !message.command) return;
      let reply;
      try {
        reply = { ok: true, data: await session.run(message.command) };
      } catch (error) {
        reply = { ok: false, error: error.message };
        if (error.detail) reply.detail = error.detail;
      }
      // A disconnected port cannot acknowledge an action. Never replay it.
      if (port === current) {
        try { current.postMessage({ id: message.id, reply }); } catch { /* Already closed. */ }
      }
    });
    current.onDisconnect.addListener(() => {
      session.disconnect();
      const reason = chrome.runtime.lastError?.message;
      const wasReady = ready;
      ready = false;
      detail ||= reason || "本机连接已关闭";
      port = connecting = undefined;
      finish(state());
      // Recover once from an established host that exited. A missing host or a
      // second profile waits for an explicit retry instead of a restart loop.
      if (wasReady) setTimeout(connect, 1000);
    });
  } catch (error) {
    detail = error.message;
    port = connecting = undefined;
    finish(state());
  }
  return attempt;
}

chrome.runtime.onInstalled.addListener(async ({ reason }) => {
  // Earlier versions used a missing allSites value for per-site access.
  if (reason === "install") await chrome.storage.local.set({ allSites: true });
  return connect();
});
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onSuspend?.addListener(session.disconnect);
function forgetTask(id) {
  releaseTemporaryTab(id);
  return chrome.storage.session.remove([taskKey(id), pendingKey(id)]);
}
chrome.tabs.onRemoved.addListener(forgetTask);
chrome.tabs.onActivated.addListener(({ tabId }) => forgetTask(tabId));
chrome.tabs.onMoved.addListener(releaseTemporaryTab);
chrome.tabs.onDetached.addListener(forgetTask);
chrome.tabs.onReplaced.addListener((addedId, removedId) => forgetTask(removedId));
chrome.tabs.onUpdated.addListener(async (id, info) => {
  trackTabChange(id, info);
  if (info.url || info.status === "complete") await chrome.storage.session.remove(pendingKey(id));
  if (info.url) return forgetOtherOrigin(chrome, id, info.url);
});
chrome.permissions.onRemoved.addListener(async removed => {
  if (!removed.origins?.length) return;
  const settings = await accessSettings(chrome);
  if (settings.records.allSites === true && !settings.allSites) await chrome.storage.local.remove("allSites");
  for (const url of sharedSites(settings.records)) {
    if (!await chrome.permissions.contains({ origins: [hostPattern(url)] })) {
      await chrome.storage.local.remove(siteKey(url));
    }
  }
});
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.url !== chrome.runtime.getURL("popup.html") || message?.action !== "connection") return;
  if (ready) { respond(state()); return; }
  connect().then(respond);
  return true;
});
