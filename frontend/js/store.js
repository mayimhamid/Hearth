// Live state. A WebSocket delivers one full snapshot and then every change.

import { toast } from "./ui.js";

const MAX_LOG = 1000;

export const state = {
  online: false,
  loaded: false,
  device: null,
  network: null,
  devices: [],
  sessions: [],
  server: null,
  files: { transfers: [], received: [], download_dir: "" },
  messages: [],
  settings: null,
  // Loaded on demand by pages.
  installation: null,
  help: false,
  selection: null,
};

const listeners = new Set();
let scheduled = false;

export function onChange(listener) {
  listeners.add(listener);
}

export function changed() {
  if (scheduled) return;
  scheduled = true;
  // A timer rather than an animation frame, because hidden windows do not get frames.
  setTimeout(() => {
    scheduled = false;
    for (const listener of listeners) listener(state);
  }, 30);
}

export function update(values) {
  Object.assign(state, values);
  changed();
}

// Log lines bypass rendering, because there can be hundreds per second while a server starts.
export const logListeners = { log: new Set(), "server.log": new Set() };

function upsert(list, item, key = "id") {
  const index = list.findIndex((entry) => entry[key] === item[key]);
  if (index < 0) return [...list, item];
  return list.with(index, item);
}

const handlers = {
  snapshot(data) {
    Object.assign(state, data, { online: true, loaded: true });
  },
  "device.updated"(device) {
    state.devices = upsert(state.devices, device, "device_id").sort((a, b) => a.name.localeCompare(b.name));
  },
  "device.removed"({ device_id }) {
    state.devices = state.devices.filter((device) => device.device_id !== device_id);
  },
  "session.updated"(session) {
    state.sessions = upsert(state.sessions, session);
  },
  "session.removed"({ id }) {
    state.sessions = state.sessions.filter((session) => session.id !== id);
  },
  "server.status"(server) {
    state.server = server;
  },
  "transfer.updated"(transfer) {
    const known = state.files.transfers.some((item) => item.id === transfer.id);
    const transfers = known ? upsert(state.files.transfers, transfer) : [transfer, ...state.files.transfers];
    state.files = { ...state.files, transfers };
  },
  "file.received"(file) {
    state.files = { ...state.files, received: [file, ...state.files.received] };
  },
  "network.updated"(network) {
    state.network = network;
  },
  "settings.updated"(settings) {
    state.settings = settings;
    state.device = { ...state.device, name: settings.settings.device.name };
    state.files = { ...state.files, download_dir: settings.settings.files.download_dir };
  },
  message(message) {
    state.messages = upsert(state.messages, message);
    if (message.direction === "incoming") {
      toast("info", `${message.device_name}: ${message.text.slice(0, 140)}`);
    }
  },
  notification({ level, message }) {
    toast(level, message);
  },
};

let retry = 500;

export function connect() {
  const socket = new WebSocket(`ws://${location.host}/api/v1/ws`);
  let alive = Date.now();
  const watchdog = setInterval(() => {
    if (Date.now() - alive > 40_000) socket.close(); // The hub sends a heartbeat every 15 seconds.
  }, 5_000);

  socket.addEventListener("message", ({ data }) => {
    alive = Date.now();
    retry = 500;
    const event = JSON.parse(data);
    if (event.type in logListeners) {
      const lines = event.type === "log" ? [event.data] : event.data.lines;
      for (const listener of logListeners[event.type]) listener(lines.slice(-MAX_LOG));
      return;
    }
    const handler = handlers[event.type];
    if (handler) {
      handler(event.data);
      changed();
    }
  });
  socket.addEventListener("close", () => {
    clearInterval(watchdog);
    // Nothing below may look live while the connection is gone.
    if (state.online) update({ online: false });
    setTimeout(connect, retry);
    retry = Math.min(retry * 2, 8_000);
  });
}
