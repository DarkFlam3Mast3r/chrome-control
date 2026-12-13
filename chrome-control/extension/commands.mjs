import { accessSettings, fileAccess, filePattern, fileUrl, hostPattern, isOrdinaryPage, requireFileAccess, sharedSites, siteAccess, siteKey, webUrl } from "./sites.mjs";
import { runOnPage } from "./page.mjs";
import { editMonaco } from "./monaco.mjs";
import { captureViewport } from "./screenshot.mjs";
import { closeTab, focusTab, isTemporaryTab, locateTabs, reserveTemporaryTab } from "./targets.mjs";

const reads = new Set(["read", "read-start", "controls", "wait", "check"]);
const actions = new Set([...reads, "select-text", "scroll", "click", "fill", "select", "screenshot"]);
// Task markers limit automatic discovery and distinguish duplicate URLs.
export const taskKey = tabId => "task:" + tabId;
export const pendingKey = tabId => "opening:" + tabId;
const opening = new Map();

async function currentTab(api) {
  const [tab] = await api.tabs.query({ active: true, lastFocusedWindow: true });
  return tab;
}

export async function forgetOtherOrigin(api, tabId, href) {
  const key = taskKey(tabId);
  const origin = (await api.storage.session.get(key))[key];
  if (origin && origin !== webUrl(href)?.origin) await api.storage.session.remove(key);
}

async function listTabs(api) {
  const settings = await accessSettings(api);
  const allowed = new Set();
  for (const site of sharedSites(settings.records)) {
    if (await api.permissions.contains({ origins: [hostPattern(site)] })) allowed.add(site.origin);
  }
  const tasks = settings.allSites ? await api.storage.session.get(null) : {};
  const taskOrigins = Object.entries(tasks).filter(([key]) => key.startsWith("task:")).map(([, origin]) => origin);
  const origins = [...allowed, ...taskOrigins];
  const patterns = [...new Set(origins.map(origin => hostPattern(new URL(origin))))];
  const candidates = patterns.length ? await api.tabs.query({ url: patterns }) : [];
  const tabs = candidates.filter(tab => {
    const u = webUrl(tab.url);
    return !tab.incognito && isOrdinaryPage(u) && settings.records[siteKey(u)] !== false &&
      (allowed.has(u.origin) || tasks[taskKey(tab.id)] === u.origin);
  });
  if (settings.allSites) {
    const tab = await currentTab(api);
    if (tab && !tab.incognito && !tabs.some(t => t.id === tab.id) &&
        await siteAccess(api, webUrl(tab.url), settings) !== "none") tabs.push(tab);
  }
  if (await fileAccess(api)) {
    const files = await api.tabs.query({ url: [filePattern], windowType: "normal" });
    tabs.push(...files.filter(tab => !tab.incognito && fileUrl(tab.url)));
  }
  return { tabs: tabs.map(({ id, title, url, active }) => ({ id, title, url, active })) };
}

async function openTab(api, command) {
  const file = fileUrl(command.url);
  if (file) {
    await requireFileAccess(api);
    const matches = (await api.tabs.query({ url: [filePattern], windowType: "normal" }))
      .filter(tab => !tab.incognito && !tab.pendingUrl && fileUrl(tab.url)?.href === file.href);
    const selected = await currentTab(api);
    const tab = matches.find(item => item.id === selected?.id) ?? matches[0];
    if (!tab) throw new Error("LOCAL_TAB_NOT_OPEN");
    if (command.action === "open" && command.focus && selected?.id !== tab.id) {
      await api.tabs.update(tab.id, { active: true });
      await api.windows.update(tab.windowId, { focused: true });
    }
    return { tabId: tab.id, requestedUrl: file.href, siteShared: true, reused: true };
  }
  const url = webUrl(command.url);
  const focus = command.action === "open" && command.focus === true;
  if (!url && !/^(?:chrome(?:-extension|-untrusted)?|about|blob|devtools|view-source):/i.test(command.url)) {
    throw new Error("WEB_URL_REQUIRED");
  }
  if (!isOrdinaryPage(url)) {
    const { tabs } = await locateTabs(api, command.url);
    const target = tabs.find(tab => tab.selected) ?? (tabs.length === 1 ? tabs[0] : undefined);
    if (!target) throw new Error(tabs.length ? "AMBIGUOUS_TAB" : "TAB_NOT_FOUND");
    if (focus && !target.selected) await focusTab(api, target.id, target.url || target.title);
    return { tabId: target.id, requestedUrl: command.url, route: "browser-ui", siteShared: false, reused: true };
  }
  if (focus) return findOrCreateTab(api, url, true);
  // Serialize just the lookup and creation for this URL, never the navigation.
  const previous = opening.get(url.href) ?? Promise.resolve();
  const request = previous.catch(() => {}).then(() => findOrCreateTab(api, url, false, command.action === "open-temporary"));
  opening.set(url.href, request);
  try { return await request; }
  finally { if (opening.get(url.href) === request) opening.delete(url.href); }
}

async function pendingTab(api, url) {
  const records = await api.storage.session.get(null);
  for (const [key, href] of Object.entries(records)) {
    if (!key.startsWith("opening:") || href !== url.href) continue;
    const id = Number(key.slice("opening:".length));
    if (isTemporaryTab(id)) continue;
    let tab;
    try { tab = await api.tabs.get(id); }
    catch (error) { if (!/No tab with id/i.test(error.message)) throw error; }
    if (tab && !tab.incognito && tab.status === "loading" &&
        (tab.pendingUrl ? tab.pendingUrl === href : !tab.url || tab.url === "about:blank" || tab.url === href)) return tab;
    await api.storage.session.remove(key);
  }
}

async function findOrCreateTab(api, url, focus, temporary = false) {
  const access = await siteAccess(api, url, await accessSettings(api, [siteKey(url)]));
  const siteShared = access !== "none";
  if (temporary && !siteShared) throw new Error("SITE_NOT_SHARED");
  if (siteShared) {
    const sameHost = await api.tabs.query({ url: [hostPattern(url)] });
    // A temporary page may disappear as soon as another reader finishes.
    const exact = sameHost.filter(t => !t.incognito && !t.pendingUrl && (focus || !isTemporaryTab(t.id)) &&
      (!temporary || (!t.frozen && !t.discarded)) && webUrl(t.url)?.href === url.href);
    const current = await currentTab(api);
    let existing = exact.length === 1 ? exact[0] : exact.find(t => t.id === current?.id);
    if (!existing && exact.length > 1) {
      const tasks = await api.storage.session.get(null);
      const tracked = exact.filter(t => tasks[taskKey(t.id)] === url.origin);
      if (tracked.length !== 1) throw new Error("AMBIGUOUS_TAB");
      existing = tracked[0];
    }
    if (existing) {
      if (focus && existing.id !== current?.id) {
        await api.tabs.update(existing.id, { active: true });
        await api.windows.update(existing.windowId, { focused: true });
      }
      return { tabId: existing.id, requestedUrl: url.href, siteShared, reused: true };
    }
  }
  const create = { url: url.href, active: focus };
  if (!focus) {
    const pending = await pendingTab(api, url);
    if (pending) return { tabId: pending.id, requestedUrl: url.href, siteShared, reused: true };
    // An explicit existing window also prevents Chrome from creating its first window in the foreground.
    const normal = { active: true, windowType: "normal" };
    let [host] = await api.tabs.query({ ...normal, lastFocusedWindow: true });
    if (!host || host.incognito) host = (await api.tabs.query(normal)).find(t => !t.incognito);
    if (!host) throw new Error("NO_BACKGROUND_WINDOW");
    create.windowId = host.windowId;
  }
  const tab = await api.tabs.create(create);
  const result = { tabId: tab.id, requestedUrl: url.href, siteShared, reused: false };
  if (!focus && !tab.incognito) {
    if (temporary && !tab.active) result.closeToken = reserveTemporaryTab(tab, url.href);
    const records = {};
    if (tab.pendingUrl || tab.url !== url.href || tab.status === "loading") records[pendingKey(tab.id)] = url.href;
    if (access === "all-sites") records[taskKey(tab.id)] = url.origin;
    if (Object.keys(records).length) {
      try { await api.storage.session.set(records); }
      catch (error) {
        // A failed open cannot deliver the token to the reader's cleanup block.
        if (result.closeToken) {
          try { await closeTab(api, { tabId: tab.id, closeToken: result.closeToken }); }
          catch (cleanup) { error.detail = cleanup.message; }
        }
        throw error;
      }
    }
  }
  return result;
}

async function runOnce(api, command) {
  const tab = await api.tabs.get(command.tabId);
  if (!tab) throw new Error("INVALID_TAB");
  const file = fileUrl(tab.url);
  const url = file || webUrl(tab.url);
  const loading = tab.status === "loading";
  const fullLoad = command.action === "screenshot" || (command.action === "wait" && command.condition === "ready");
  if (tab.pendingUrl || (loading && (!url || fullLoad))) throw new Error("PAGE_LOADING");
  if (tab.incognito || (!file && !isOrdinaryPage(url))) throw new Error("SITE_NOT_SHARED");
  if (file) await requireFileAccess(api);
  const access = file ? "file" : await siteAccess(api, url, await accessSettings(api, [siteKey(url)]));
  if (access === "none") throw new Error("SITE_NOT_SHARED");
  if (tab.discarded) throw new Error("TAB_DISCARDED");
  if (tab.frozen) throw new Error("TAB_FROZEN");
  if (command.action === "screenshot") return captureViewport(api, tab);
  // A committed document can already have working controls while images load.
  const requireParsed = loading && !["read", "read-start", "wait"].includes(command.action);
  const target = command.documentId ? { tabId: tab.id, documentIds: [command.documentId] } : { tabId: tab.id, frameIds: [0] };
  const [frame] = await api.scripting.executeScript({
    target, world: "ISOLATED", injectImmediately: !fullLoad, func: runOnPage, args: [command, url.href, requireParsed]
  });
  if (!frame || frame.frameId !== 0 || !frame.result) throw new Error("NO_PAGE_RESULT");
  if (frame.result.error) throw new Error(frame.result.error);
  let data = frame.result;
  if (data.monacoUri) {
    // An isolated-world reference, URL and document must match before entering
    // the page context. Never send arbitrary commands or return page objects.
    if (!frame.documentId || !["fill", "check"].includes(command.action)) throw new Error("STALE_REF");
    const [edited] = await api.scripting.executeScript({
      target: { tabId: tab.id, documentIds: [frame.documentId] }, world: "MAIN", injectImmediately: true,
      func: editMonaco, args: [command.action, url.href, data.monacoUri, command.value]
    });
    if (edited?.frameId !== 0 || edited.documentId !== frame.documentId || !edited.result) throw new Error("NO_PAGE_RESULT");
    if (edited.result.error) throw new Error(edited.result.error);
    if (typeof edited.result.matched !== "boolean") throw new Error("NO_PAGE_RESULT");
    data = { editor: "monaco", matched: edited.result.matched };
  }
  if (reads.has(command.action)) {
    // Follow the requested tab even if the user selects a different one.
    const after = await api.tabs.get(tab.id);
    if (after?.url !== tab.url || after.pendingUrl) throw new Error("PAGE_CHANGED");
  }
  return { ...data, documentId: frame.documentId };
}

async function waitForPage(api, command) {
  const timeout = command.timeoutMs ?? 8000;
  if (!Number.isInteger(timeout) || timeout < 0 || timeout > 10000) throw new Error("INVALID_TIMEOUT");
  if (command.action === "wait" && !["ready", "text", "gone"].includes(command.condition)) throw new Error("INVALID_CONDITION");
  // A fresh page can render its first paragraph well before its last. Poll from
  // the worker so background-page timer throttling cannot hold up a short read.
  if (command.action === "read-start" && !command.value && timeout >= 1000 && isTemporaryTab(command.tabId)) {
    command = { ...command, settleMs: 750 };
  }
  const deadline = Date.now() + timeout;
  let lastResult;
  for (;;) {
    try {
      const result = await runOnce(api, command);
      if (result.matched) return result;
      lastResult = result;
    } catch (error) {
      if (!["PAGE_LOADING", "PAGE_CHANGED"].includes(error.message) &&
          !/^(?:Frame with ID 0 was removed|The frame was removed)\.?$/i.test(error.message)) throw error;
      lastResult = undefined;
    }
    const remaining = deadline - Date.now();
    if (remaining <= 0) {
      const error = new Error(lastResult?.reason || "WAIT_TIMEOUT");
      if (lastResult?.url) error.detail = lastResult.url;
      throw error;
    }
    await new Promise(resolve => setTimeout(resolve, Math.min(250, remaining)));
  }
}

export async function dispatch(api, command) {
  const { action } = command;
  if (action === "status") {
    const { allSites } = await accessSettings(api, []);
    return { browser: "Chrome", version: api.runtime.getManifest().version, connected: true, allSites };
  }
  if (action === "tabs") return listTabs(api);
  if (action === "locate") return locateTabs(api, command.value);
  if (action === "focus-tab") return focusTab(api, command.tabId, command.value);
  if (action === "close") return closeTab(api, command);
  // Older workers reject open-background; a new CLI cannot silently activate a tab through an old worker.
  if (action === "open" || action === "open-background" || action === "open-temporary") return openTab(api, command);
  if (!actions.has(action)) throw new Error("UNKNOWN_ACTION");
  if (!Number.isInteger(command.tabId) || command.tabId < 0) throw new Error("INVALID_TAB");
  if (!Number.isSafeInteger(command.offset ?? 0) || (command.offset ?? 0) < 0) throw new Error("INVALID_OFFSET");
  if (command.action === "read-start" && command.value !== undefined &&
      (typeof command.value !== "string" || !command.value.trim() || command.value.length > 16000)) throw new Error("INVALID_VALUE");
  if (command.snapshotId !== undefined && (action !== "read" || !command.documentId ||
      typeof command.snapshotId !== "string" || !command.snapshotId)) throw new Error("INVALID_SNAPSHOT");
  if (["fill", "check", "select", "select-text"].includes(action) || (action === "wait" && command.condition !== "ready")) {
    if (typeof command.value !== "string" || command.value.length > 16000 ||
        (["select-text", "wait"].includes(action) && !command.value.trim())) throw new Error("INVALID_VALUE");
  }
  if (action === "select-text" && command.occurrence !== undefined &&
      (!Number.isSafeInteger(command.occurrence) || command.occurrence < 1)) throw new Error("INVALID_OCCURRENCE");
  if (action === "scroll" && !["up", "down"].includes(command.direction)) throw new Error("INVALID_DIRECTION");
  return action === "wait" || action === "read-start" ? waitForPage(api, command) : runOnce(api, command);
}
