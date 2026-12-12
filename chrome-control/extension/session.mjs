import { dispatch } from "./commands.mjs";
import { isTemporaryTab } from "./targets.mjs";

// Chrome has one power request per extension. Share it across overlapping work
// and the optional timed interval between commands. Never request the display.
export function createSession(api) {
  const active = new Set();
  const betweenReads = new Map();
  let until = 0;
  let timer;
  let holding = false;
  const supported = Boolean(api.power?.requestKeepAwake && api.power?.releaseKeepAwake);

  function update() {
    const needed = active.size > 0 || betweenReads.size > 0 || until > Date.now();
    if (!supported || holding === needed) return;
    if (needed) api.power.requestKeepAwake("system");
    else api.power.releaseKeepAwake();
    holding = needed;
  }

  function status() {
    return { supported, holding, until: until > Date.now() ? new Date(until).toISOString() : null };
  }

  function resume(tabId) {
    clearTimeout(betweenReads.get(tabId));
    betweenReads.delete(tabId);
  }

  // PowerShell starts a separate native client for each step. Cover the gap
  // until the next step, with a short limit in case the reader was cancelled.
  function waitForNextStep(tabId) {
    resume(tabId);
    betweenReads.set(tabId, setTimeout(() => {
      betweenReads.delete(tabId);
      update();
    }, 3000));
  }

  function setAwakeMinutes(minutes) {
    if (!Number.isInteger(minutes) || minutes < 0 || minutes > 120) throw new Error("INVALID_DURATION");
    if (minutes && !supported) throw new Error("POWER_UNAVAILABLE");
    clearTimeout(timer);
    until = minutes ? Date.now() + minutes * 60000 : 0;
    if (minutes) timer = setTimeout(() => setAwakeMinutes(0), minutes * 60000);
    update();
    return status();
  }

  async function run(command) {
    if (command.action === "awake") return setAwakeMinutes(command.minutes);
    if (command.action === "status") return { ...await dispatch(api, command), power: status() };
    if (!supported || ["tabs", "locate"].includes(command.action)) return dispatch(api, command);

    // The native host times out after 15 s. A frozen renderer must not keep
    // the machine awake indefinitely, even if executeScript never settles.
    const timeout = setTimeout(release, 20000);
    function release() {
      clearTimeout(timeout);
      if (active.delete(timeout)) update();
    }
    active.add(timeout);
    resume(command.tabId);
    const reading = command.action === "read-start" || command.action === "read";
    let nextTab;
    try {
      update();
      const data = await dispatch(api, command);
      if (command.action === "open-temporary" && data.siteShared) nextTab = data.tabId;
      if (reading && data.nextOffset != null) nextTab = command.tabId;
      return data;
    } finally {
      if (reading && isTemporaryTab(command.tabId)) nextTab = command.tabId;
      if (active.has(timeout) && nextTab !== undefined) waitForNextStep(nextTab);
      release();
    }
  }

  function disconnect() {
    for (const timeout of active) clearTimeout(timeout);
    active.clear();
    for (const timeout of betweenReads.values()) clearTimeout(timeout);
    betweenReads.clear();
    setAwakeMinutes(0);
  }
  return { run, disconnect };
}
