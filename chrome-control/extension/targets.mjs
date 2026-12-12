import { accessSettings, fileAccess, fileUrl, isOrdinaryPage, siteAccess, siteKey, webUrl } from "./sites.mjs";

// Only the worker which created a temporary tab can automatically close it.
// Losing ownership on restart is safer than recovering it by URL or tab ID.
const temporaryTabs = new Map();

export function reserveTemporaryTab(tab, url) {
  const token = crypto.randomUUID();
  temporaryTabs.set(tab.id, { token, url, windowId: tab.windowId });
  return token;
}

export function isTemporaryTab(id) {
  return temporaryTabs.has(id);
}

export function releaseTemporaryTab(id) {
  temporaryTabs.delete(id);
}

export function trackTabChange(id, info) {
  const owned = temporaryTabs.get(id);
  if (owned && ((info.url && info.url !== owned.url) || info.pinned || info.groupId >= 0 || info.audible)) {
    releaseTemporaryTab(id);
  }
}

export async function closeTab(api, { tabId, url, closeToken }) {
  if (!Number.isInteger(tabId) || tabId < 0 || (url === undefined) === (closeToken === undefined)) {
    throw new Error("INVALID_TARGET");
  }
  const automatic = closeToken !== undefined;
  const owned = temporaryTabs.get(tabId);
  if (automatic && (!owned || owned.token !== closeToken)) throw new Error("TAB_NOT_OWNED");
  if (!automatic && (typeof url !== "string" || !url.trim())) throw new Error("INVALID_TARGET");

  let tab;
  try { tab = await api.tabs.get(tabId); }
  catch (error) {
    if (!/No tab with id/i.test(error.message)) throw error;
  }
  if (!tab) {
    releaseTemporaryTab(tabId);
    return { tabId, closed: false, reason: "TAB_NOT_FOUND" };
  }
  if (tab.incognito || tab.pinned) {
    releaseTemporaryTab(tabId);
    throw new Error("TAB_PROTECTED");
  }
  if (automatic) {
    if (temporaryTabs.get(tabId) !== owned || tab.windowId !== owned.windowId ||
        tab.active || tab.highlighted || tab.audible || tab.groupId >= 0) {
      releaseTemporaryTab(tabId);
      throw new Error("TAB_NOT_OWNED");
    }
    const initialLoad = tab.pendingUrl === owned.url && (!tab.url || tab.url === "about:blank");
    if ((!initialLoad && tab.url !== owned.url) || (tab.pendingUrl && tab.pendingUrl !== owned.url)) {
      releaseTemporaryTab(tabId);
      throw new Error("TARGET_CHANGED");
    }
  } else if (tab.pendingUrl || tab.url !== url) {
    // A title can be duplicated or changed by the page. Manual close needs the exact URL.
    throw new Error("TARGET_CHANGED");
  }
  // Consume the token before yielding to another close on the same tab.
  releaseTemporaryTab(tabId);
  await api.tabs.remove(tabId);
  return { tabId, closed: true };
}

function matches(tab, text) {
  if (tab.url === text) return true;
  // A document title such as "PDF: Chapter 1" is also a valid URL scheme prefix.
  if (!/^(?:[a-z][a-z\d+.-]*:\/\/|about:|blob:|data:|devtools:|javascript:|view-source:)/i.test(text)) return tab.title === text;
  if (!tab.url) return false;
  return tab.url === webUrl(text)?.href || (/^chrome:\/\/[\w-]+$/i.test(text) && tab.url === text + "/");
}

async function route(api, tab, settings, selected) {
  const url = webUrl(tab.url);
  const file = fileUrl(tab.url);
  if (file) {
    if (!await fileAccess(api)) return "file-permission";
  } else {
    if (!isOrdinaryPage(url)) return "browser-ui";
    if (settings.records[siteKey(url)] === false) return "excluded";
    const access = await siteAccess(api, url, settings);
    if (access === "none") return "site-permission";
    if (access === "current-tab" && !selected) {
      const key = "task:" + tab.id;
      if ((await api.storage.session.get(key))[key] !== url.origin) return "select-or-share";
    }
  }
  return /\.pdf$/i.test((file || url).pathname) ? "pdf-candidate" : "page";
}

export async function locateTabs(api, text) {
  if (text !== undefined && (typeof text !== "string" || !text.trim())) throw new Error("INVALID_TARGET");
  const [current] = await api.tabs.query({ active: true, lastFocusedWindow: true });
  const candidates = text === undefined ? [current] : await api.tabs.query({ windowType: "normal" });
  const named = candidates.filter(tab => tab && !tab.incognito && (text === undefined || matches(tab, text)));
  named.sort((a, b) => a.windowId - b.windowId || a.index - b.index);
  const settings = await accessSettings(api);
  const tabs = await Promise.all(named.map(async tab => {
    const selected = tab.id === current?.id;
    // A browser-generated title for an inline URL can itself contain the document.
    const inline = /^(data|javascript):/i;
    const url = inline.test(tab.url || "") ? undefined : tab.url;
    const title = inline.test(tab.title || "") ? undefined : tab.title;
    return { id: tab.id, windowId: tab.windowId, index: tab.index, title, url, selected, pinned: Boolean(tab.pinned),
      frozen: Boolean(tab.frozen), discarded: Boolean(tab.discarded),
      route: await route(api, tab, settings, selected) };
  }));
  return { tabs };
}

export async function focusTab(api, tabId, expected) {
  if (!Number.isInteger(tabId) || tabId < 0 || typeof expected !== "string" || !expected.trim()) throw new Error("INVALID_TARGET");
  const tab = await api.tabs.get(tabId);
  if (!tab || tab.incognito || tab.pendingUrl || !matches(tab, expected)) throw new Error("TARGET_CHANGED");
  await api.tabs.update(tabId, { active: true });
  await api.windows.update(tab.windowId, { focused: true });
  const [current] = await api.tabs.query({ active: true, lastFocusedWindow: true });
  if (current?.id !== tabId || current.pendingUrl || !matches(current, expected)) throw new Error("TARGET_CHANGED");
  return { tabId, selected: true };
}
