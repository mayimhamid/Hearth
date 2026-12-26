// The connection boxes and the help panel that explains what is wrong and how to fix it.

import { api } from "./api.js";
import { h } from "./dom.js";
import { glyph } from "./drawings.js";
import { state, update } from "./store.js";
import { button, defineActions, dot, toast } from "./ui.js";

/** Each check returns [kind, short state, why and what to do]. */
function checks({ online, network, installation: cs2, devices }) {
  const blocked = devices.filter((device) => device.state === "unreachable").map((device) => device.name);
  const result = { api: ["ok", "Connected", "The app on this PC is running."] };
  if (!online) result.api = ["bad", "Not connected", "The app's background part stopped. It reconnects by itself. If it does not, close the app and start it again."];

  if (!online || !cs2) result.cs2 = ["", "Checking", "Looking for CS2 on this PC."];
  else if (cs2.client_running) result.cs2 = ["ok", "Running", "The game is open on this PC."];
  else if (cs2.client_installed) result.cs2 = ["warn", "Not open", "CS2 is installed but closed. Start it before you announce a Practice room. Join opens it for you."];
  else if (cs2.steam_found) result.cs2 = ["bad", "Not installed", "Steam is here, but CS2 is not. Install it from your Steam library."];
  else result.cs2 = ["bad", "No Steam", "Install Steam, sign in and install CS2. You need both to play."];

  if (!online) result.network = ["", "Unknown", "Waiting for the app."];
  else if (network.state === "offline") result.network = ["bad", "Offline", "Join the same Wi-Fi as your friends or plug in a network cable."];
  else if (network.problems.length) result.network = ["warn", network.primary_ip, network.problems.join(" ")];
  else if (blocked.length) result.network = ["warn", network.primary_ip, `${blocked.join(", ")} was found but does not answer. Run setup_firewall.bat on that PC.`];
  else if (network.firewall_rules === false) result.network = ["warn", network.primary_ip, "You are on the network, but Windows Firewall may hide you from other PCs. Allow Hearth once on every PC."];
  else result.network = ["ok", network.primary_ip, "You are on the network. If a friend is missing: same Wi-Fi (not a guest network), app open on both PCs, and no client isolation in the router."];
  return result;
}

const NAMES = { api: "API", cs2: "CS2", network: "Network" };

const box = (kind, picture, name, value) => [picture, h("span", {}, name), h("small", { class: "num ellipsis" }, kind === null ? null : dot(kind), value)];
const tile = (name) => h("span", { class: "tile" }, glyph(name));

/** One box per connection, between this PC and the help button. */
export function boxes(state) {
  const entries = Object.entries(checks(state));
  const alert = entries.some(([, [kind]]) => kind === "warn" || kind === "bad");
  return [
    h("div", { class: "box" }, box(null, h("img", { src: "/assets/icon.svg", alt: "" }), "Hearth", state.device.name)),
    ...entries.map(([key, [kind, label]]) => h("div", { class: `box ${kind}` }, box(kind, tile(key), NAMES[key], label))),
    h("button", { type: "button", class: `box ${alert ? "warn" : ""}`, "data-action": "help", "aria-expanded": String(state.help) },
      box(null, tile("help"), "Help", alert ? "See what to do" : "All fine")),
  ];
}

export function guide(state) {
  if (!state.help) return [];
  return h("div", { class: "guide" }, Object.entries(checks(state)).map(([key, [kind, label, text]]) =>
    h("div", {}, h("span", { class: "row" }, dot(kind), h("strong", {}, NAMES[key])),
      h("span", {}, h("strong", {}, `${label}. `), h("span", { class: "muted" }, text)),
      key === "network" && state.network.firewall_rules === false && state.online ? button("Allow in Windows Firewall", "firewall", { kind: "primary" }) : null)));
}

defineActions({
  help: () => update({ help: !state.help }),
  async firewall() {
    await api("POST", "/settings/firewall");
    toast("info", "The setup is running. This box turns blue when the rules are there.");
  },
});

async function refresh() {
  if (!state.online) return;
  try {
    update({ installation: await api("GET", "/cs2/installation") });
  } catch {
    // The API indicator already shows that the app does not answer.
  }
}
setInterval(refresh, 8_000);
setTimeout(refresh, 250);
