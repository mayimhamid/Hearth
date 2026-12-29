import { api } from "../api.js";
import { h } from "../dom.js";
import { scene } from "../drawings.js";
import { state, update } from "../store.js";
import { button, copy, defineActions, field, hero, openForm, tag, toast } from "../ui.js";

const OPEN = ["room_open", "server_ready"];
const directWifi = (network) => network?.interfaces.some((item) =>
  item.ip === network.primary_ip && item.kind === "wifi" && item.prefix === 32);

export function render(state) {
  const rooms = state.sessions.filter((room) => !room.is_host);
  const online = state.devices.filter((device) => device.state === "connected").length;
  return [
    hero("Connect", directWifi(state.network)
      ? `Direct Wi-Fi · Your IP is ${state.network.primary_ip}. On both PCs, use Add by IP and enter the other PC’s address.`
      : "Pick a room on your network. Join opens CS2 and connects you.", scene("connect", { on: online }),
      [[rooms.length, rooms.length === 1 ? "Room" : "Rooms"], [online, online === 1 ? "PC online" : "PCs online"]],
      [button("Search again", "discover"), button("Add by IP", "add-device", { kind: "quiet" })]),
    rooms.length
      ? h("div", { class: "card" }, h("div", { class: "list" }, rooms.map(roomCard)))
      : h("div", { class: "card" }, h("h2", {}, "Rooms"),
          h("p", { class: "empty" }, online ? `${online} other ${online === 1 ? "PC is" : "PCs are"} online. A room appears here as soon as someone hosts one.` : "Waiting for other PCs. The host needs this app open on the same network.")),
  ];
}

export function status(room) {
  if (!room.host_reachable) return ["bad", "Host not reachable"];
  if (room.state === "server_ready") {
    if (room.accepts_players === null) return ["busy", "Signing in to Steam"];
    return room.accepts_players ? ["ok", "Ready"] : ["warn", "Server is not signed in to Steam"];
  }
  if (room.state === "room_open") return room.room_answers ? ["ok", "Ready"] : ["warn", "Announced, not confirmed"];
  return room.state === "server_failed" ? ["bad", "Server failed"] : ["", "Closed"];
}

function roomCard(room) {
  const open = OPEN.includes(room.state) && room.host_reachable;
  const facts = [`Admin: ${room.host_name}`];
  if (room.map) facts.push(room.map);
  if (room.players_in_game !== null) facts.push(`${room.players_in_game} playing`);
  if (room.password_required) facts.push("Password");
  return h("div", { class: "room", "data-key": room.id },
    h("div", { class: "stack" }, h("bdi", { class: "name" }, room.name),
      h("div", { class: "row" }, tag(status(room)), h("span", { class: "muted small" }, facts.join("  ·  ")))),
    h("div", { class: "row" }, room.joined
      ? [button("Launch CS2", "launch-game", { id: room.id, disabled: !room.connection }), button("Leave", "leave-room", { id: room.id, kind: "quiet" })]
      : button("Join", "join-room", { id: room.id, kind: "primary big", disabled: !open })),
    room.joined && room.connection ? command(room) : null);
}

export function command(room) {
  return h("div", { class: "wide stack" },
    h("div", { class: "command" }, h("code", {}, room.connection.command), button("Copy", "copy-command", { id: room.id })),
    h("p", { class: "muted small" }, room.is_host
      ? "If someone does not connect automatically, they can paste this into the CS2 console (~ key)."
      : "If CS2 does not connect by itself, paste this into its console (~ key)."));
}

const LAUNCH = {
  steam_url: "CS2 is already open and often ignores Steam's request. If nothing happens, press Copy and paste the command into its console (~).",
  applaunch: "Steam is starting CS2.",
};
const find = (id) => state.sessions.find((room) => room.id === id);

async function join(id, password) {
  const { session, launch_message: launched } = await api("POST", `/sessions/${id}/join`, { password });
  update({ sessions: state.sessions.map((room) => (room.id === id ? session : room)) });
  if (!session.connection) toast("warning", "Joined, but the game has no address yet.");
  else if (session.connection.verified) toast("success", launched ? "The game answered. CS2 is connecting." : "The game answered. The connect command is ready.");
  else toast("warning", launched ? "The game did not answer this PC. CS2 will try anyway. If it fails, paste the command." : "The game did not answer this PC. Try the command in the CS2 console.");
}

defineActions({
  async discover() {
    const { devices } = await api("GET", "/discover");
    update({ devices });
    if (!devices.length) toast("info", "Nobody answered.");
  },
  "add-device"() {
    const direct = directWifi(state.network);
    openForm([
      h("h2", {}, direct ? "Direct Wi-Fi (/32)" : "Add by IP"),
      h("p", { class: "muted" }, direct
        ? `Give your friend ${state.network.primary_ip}. Enter their IP here. Approve Windows on both PCs to route all traffic to this IP over Wi-Fi and allow Hearth and CS2 ports from it until Hearth exits. Only add trusted PCs.`
        : "Only needed when the router blocks automatic discovery. The host sees its IP at the top of the app."),
      field(direct ? "Other PC’s IP" : "Host IP", h("input", { name: "ip", dir: "ltr", required: true, placeholder: "192.168.1.20", autofocus: true })),
    ], direct ? "Allow and connect" : "Connect", async (data) => {
      const ip = data.get("ip").trim();
      await api("POST", "/devices/probe", { ip, direct_wifi: direct });
      if (direct) toast("info", `Wi-Fi path ready for ${ip}. Add this PC on the other side too. If no room appears, check the host and try Search again.`);
    });
  },
  "join-room"(id) {
    if (!find(id).password_required) return join(id, null);
    openForm([h("h2", {}, "Room password"), field("Password from the admin", h("input", { name: "password", type: "password", required: true, autofocus: true }))],
      "Join", (data) => join(id, data.get("password")));
  },
  "leave-room": (id) => api("POST", `/sessions/${id}/leave`),
  async "launch-game"(id) {
    toast("info", LAUNCH[(await api("POST", `/sessions/${id}/launch`)).method] ?? "Steam was asked to start CS2.");
  },
  "copy-command": (id) => copy(find(id).connection.command),
});
