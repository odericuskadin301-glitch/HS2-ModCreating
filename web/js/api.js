// QWebChannel 封裝：同步查詢 + 非同步任務 Promise + 日誌訂閱
let bridge = null;
let seq = 0;
const pending = new Map();
let activeLog = null;

export function initBridge() {
  return new Promise((resolve) => {
    new QWebChannel(qt.webChannelTransport, (channel) => {
      bridge = channel.objects.bridge;
      bridge.logReady.connect((level, message) => {
        if (activeLog) activeLog(level, message);
      });
      bridge.taskFinished.connect((id, json) => {
        const entry = pending.get(id);
        if (!entry) return;
        pending.delete(id);
        entry.done();
        let result;
        try { result = JSON.parse(json); }
        catch { result = { ok: false, error: json }; }
        entry.resolve(result);
      });
      resolve(bridge);
    });
  });
}

export function call(method, ...args) {
  return new Promise((resolve) => {
    bridge[method](...args).then((raw) => {
      try { resolve(typeof raw === 'string' ? JSON.parse(raw) : raw); }
      catch { resolve(raw); }
    });
  });
}

export function constants() { return call('constants'); }
export function getSetting(key) { return call('getSetting', key); }
export function setSetting(key, value) { return call('setSetting', key, value); }
export function defaultBlender() { return call('defaultBlender'); }
export function defaultSb3u() { return call('defaultSb3u'); }
export function generateModId() { return call('generateModId'); }
export function previewTemplate(addr) { return call('previewTemplate', addr); }
export function createSample(parent, type) { return call('createSample', parent, type); }
export function browseFile(title, filter, start = '') { return call('browseFile', title, filter, start); }
export function browseSave(title, filter, start = '') { return call('browseSave', title, filter, start); }
export function browseDir(title, start = '') { return call('browseDir', title, start); }

export function runTask(kind, data, logHandler) {
  const id = `t${++seq}`;
  activeLog = logHandler || null;
  return new Promise((resolve) => {
    pending.set(id, { resolve, done: () => { activeLog = null; } });
    bridge.runTask(id, JSON.stringify({ kind, data }));
  });
}
