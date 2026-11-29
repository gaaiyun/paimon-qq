importScripts("pairing.js", "settings.js", "extract.js");

const utf8 = new TextEncoder();
const hex = bytes => Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, "0")).join("");
const fromHex = text => Uint8Array.from(text.match(/../g) || [], s => parseInt(s, 16));
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
let running = false, pollAbort, revision = 0;
const owned = new Map();
chrome.tabs.onActivated.addListener(({tabId}) => { if (owned.has(tabId)) owned.set(tabId, true); });
chrome.tabs.onRemoved.addListener(id => owned.delete(id));

async function rpc(path, data, signal) {
  const key = await crypto.subtle.importKey("raw", fromHex(PAIMON_PAIR), {name:"HMAC", hash:"SHA-256"}, false, ["sign", "verify"]);
  const nonce = hex(crypto.getRandomValues(new Uint8Array(16)));
  const stamp = String(Math.floor(Date.now()/1000)), body = JSON.stringify(data);
  const mac = await crypto.subtle.sign("HMAC", key, utf8.encode(["request", path, stamp, nonce, body].join("\n")));
  const response = await fetch("http://127.0.0.1:48763" + path, {
    method:"POST", credentials:"omit", cache:"no-store", redirect:"error", signal,
    headers:{"Content-Type":"application/json","X-Paimon-Pair":[stamp, nonce, hex(mac)].join(".")}, body,
  });
  const text = await response.text(), proof = response.headers.get("X-Paimon-Proof") || "";
  if (!response.ok || text.length > 1000 || !/^[0-9a-f]{64}$/.test(proof) ||
      !await crypto.subtle.verify("HMAC", key, fromHex(proof), utf8.encode(["response", nonce, text].join("\n")))) {
    throw new Error("Local bridge unavailable");
  }
  return JSON.parse(text);
}

async function enabledSites() {
  const {enabled = {}} = await chrome.storage.local.get("enabled");
  const sites = [];
  for (const [site, feed] of Object.entries(FEEDS)) {
    if (enabled[site] === true && await chrome.permissions.contains({origins:feed.origins})) sites.push(site);
  }
  return sites;
}

async function readJob(job, version) {
  if (await chrome.idle.queryState(120) === "locked") return [];
  const windows = (await chrome.windows.getAll({windowTypes:["normal"], populate:false})).filter(w => !w.incognito);
  const window = windows.find(w => w.state !== "minimized") ?? windows[0];
  if (!window || revision !== version || !Object.hasOwn(FEEDS, job.site)) return [];
  const stop = job.expires - 250;
  if (Date.now() >= stop) return [];
  const tab = await chrome.tabs.create({windowId:window.id, active:false, url:FEEDS[job.site].url});
  owned.set(tab.id, !!tab.active);
  try {
    await chrome.action.setBadgeText({text:"读取"});
    while (revision === version && Date.now() < stop && owned.get(tab.id) === false) {
      const state = await chrome.tabs.get(tab.id);
      if (state.active || state.pinned || state.incognito || await chrome.idle.queryState(120) === "locked") return [];
      try {
        const frames = await Promise.race([
          chrome.scripting.executeScript({target:{tabId:tab.id}, injectImmediately:true, func:collectCards, args:[job.site]}),
          delay(Math.max(0, stop-Date.now())).then(() => []),
        ]);
        const cards = frames[0]?.result;
        if (cards?.length && revision === version && owned.get(tab.id) === false && Date.now() < stop) {
          return await chrome.idle.queryState(120) === "locked" ? [] : cards;
        }
      } catch { /* Loading, redirected, or access was revoked. Only the fixed feed can produce a result. */ }
      await delay(250);
    }
    return [];
  } finally {
    const current = await chrome.tabs.get(tab.id).catch(() => null);
    if (owned.get(tab.id) === false && current && !current.active && !current.pinned) await chrome.tabs.remove(tab.id).catch(() => {});
    owned.delete(tab.id);
    await chrome.action.setBadgeText({text:(await enabledSites()).length ? "开" : ""});
  }
}

async function pump() {
  if (running || !/^[0-9a-f]{64}$/.test(PAIMON_PAIR)) return;
  running = true;
  try {
    while (true) {
      const version = revision, sites = await enabledSites();
      await chrome.action.setBadgeText({text:sites.length ? "开" : ""});
      if (version !== revision) continue;
      if (!sites.length) break;
      pollAbort = new AbortController();
      let job;
      try { ({job} = await rpc("/v1/poll", {sites}, pollAbort.signal)); }
      catch { if (version === revision) await delay(2000); continue; }
      if (!job || version !== revision || !sites.includes(job.site) ||
          !/^[0-9a-f]{32}$/.test(job.id) || !Number.isSafeInteger(job.expires) ||
          job.expires <= Date.now() || job.expires > Date.now()+6500) continue;
      const cards = await readJob(job, version).catch(() => []);
      await rpc("/v1/result", {id:job.id, cards:version === revision ? cards : []}).catch(() => {});
    }
  } finally { running = false; }
}

function wake() { void pump().catch(() => {}); }
function changed() { revision++; pollAbort?.abort(); wake(); }
function schedule() { chrome.alarms.create("paired-feed", {periodInMinutes:0.5}); wake(); }
chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onStartup.addListener(schedule);
chrome.alarms.onAlarm.addListener(alarm => { if (alarm.name === "paired-feed") wake(); });
chrome.storage.onChanged.addListener((changes, area) => { if (area === "local" && changes.enabled) changed(); });
chrome.permissions.onRemoved.addListener(changed);
chrome.permissions.onAdded.addListener(changed);
schedule();
