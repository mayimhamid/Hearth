import { api } from "../api.js";
import { clock, h } from "../dom.js";
import { scene } from "../drawings.js";
import { logListeners, state, update } from "../store.js";
import { button, confirmDialog, defineActions, field, hero, tag, toast } from "../ui.js";
import { command, status } from "./connect.js";

const MODES = { competitive: "Competitive", casual: "Casual", deathmatch: "Deathmatch", wingman: "Wingman", armsrace: "Arms Race" };
const MEMBERS = { joined: ["", "Joined"], launching: ["busy", "Starting CS2"], in_game: ["ok", "In game"], disconnected: ["bad", "Disconnected"] };

export async function enter() {
  update({ installation: await api("GET", "/cs2/installation") });
}

export function render(state) {
  const room = state.sessions.find((item) => item.is_host);
  return room ? hosting(room, state) : setup(state);
}

function setup({ installation: info, device }) {
  return [
    hero("Host a room", "You are the admin. Everyone on your network sees your room under Connect.", scene("host")),
    h("form", { class: "card", "data-form": "practice" },
      h("h2", {}, "Your room inside CS2"),
      h("ol", { class: "steps" },
        h("li", {}, "In CS2, open Play > Practice, make a room and enter the map."),
        h("li", {}, "Name the room and announce it. That is all.")),
      field("Room name", h("input", { name: "name", maxlength: 40, required: true, value: device.name })),
      h("div", { class: "row" },
        info ? tag(info.client_running ? ["ok", "CS2 is open"] : ["warn", "CS2 is not open"]) : h("span"),
        h("button", { type: "submit", class: "primary big" }, "Announce room"))),
    h("details", { class: "card", open: true }, h("summary", {}, "More reliable: dedicated server"),
      h("div", { class: "stack" },
        h("p", { class: "muted" }, "The app runs the official CS2 server on this PC and shows it to others once it really answers. Use this if friends cannot get into your Practice room."),
        info?.server_found
          ? h("form", { class: "stack", "data-form": "dedicated" },
              h("div", { class: "fields" },
                field("Room name", h("input", { name: "name", maxlength: 40, required: true, value: device.name })),
                field("Map", h("select", { name: "map", dir: "ltr" }, info.maps.map((map) => h("option", { value: map, selected: map === "de_dust2" }, map)))),
                field("Mode", h("select", { name: "mode" }, Object.entries(MODES).map(([key, label]) => h("option", { value: key }, label)))),
                field("Max players", h("input", { name: "max_players", type: "number", min: 2, max: 64, value: 10 })),
                field("Room password (optional)", h("input", { name: "password", maxlength: 64, autocomplete: "off" }))),
              h("label", { class: "check" }, h("input", { type: "checkbox", name: "bots" }), "Add bots"),
              h("div", {}, h("button", { type: "submit" }, "Start server")))
          : h("p", { class: "error" }, info ? "CS2 was not found on this PC." : "Checking for CS2"))),
  ];
}

function hosting(room, { server }) {
  const practice = room.source === "practice";
  const starting = room.state === "server_starting";
  const running = starting || room.state === "server_ready";
  const guests = room.members.filter((member) => !member.is_host);
  return [
    hero(room.name, practice || room.announced ? "Others see your room under Connect now." : "Others will see your room when the server answers.",
      scene("host", { open: ["room_open", "server_ready"].includes(room.state), guests: guests.length }),
      [[guests.length, "Joined"], [room.players_in_game ?? "–", "In game"]],
      [!practice && room.state === "server_ready" ? button("Play", "launch-game", { id: room.id, kind: "primary" }) : null,
        !practice && !running ? button("Start server again", "start-server", { id: room.id, kind: "primary" }) : null,
        button("Close room", "close-room", { id: room.id, kind: "danger" })]),
    h("div", { class: "card", "data-key": room.id },
      h("div", { class: "row" }, h("h2", {}, "Room"), tag(starting ? ["busy", "Server starting"] : status(room)), room.map ? tag(["", room.map]) : null),
      room.state === "server_failed" ? h("p", { class: "error", dir: "auto" }, room.state_detail) : null,
      room.state === "server_ready" && room.accepts_players === false
        ? h("div", { class: "stack" },
            h("p", { class: "error" }, "The server runs, but it is not signed in to Steam, so CS2 refuses every player."),
            h("p", { class: "muted small" }, "The server cannot reach Steam. The usual reason is a VPN: disconnect it on this PC, check that the internet works, close the room and start the server again.")) : null,
      practice && room.state === "server_stopped" ? h("p", { class: "error" }, "CS2 was closed. Open it and make the room again. The app notices by itself.") : null,
      room.connection ? command(room) : null,
      practice && room.state === "room_open" && !room.room_answers
        ? h("p", { class: "muted small" }, "CS2 did not answer a query, so it is not certain that other PCs can enter. If they cannot, close this room and start a dedicated server.") : null),
    h("div", { class: "card" }, h("h2", {}, "Who joined"),
      guests.length
        ? h("div", { class: "row" }, guests.map((member) => tag(MEMBERS[member.state], `${member.name}: `)))
        : h("p", { class: "muted" }, "Nobody yet.")),
    practice ? null : h("details", { class: "card" }, h("summary", {}, "Server output"),
      h("pre", { class: "console", id: "server-log", "data-static": true, tabindex: 0 })),
  ];
}

export function rendered() {
  const output = document.getElementById("server-log");
  if (!output || output.dataset.loaded) return;
  output.dataset.loaded = "1";
  api("GET", "/cs2/logs?limit=800").then((lines) => { output.replaceChildren(); append(lines); }).catch(() => {});
}

function append(lines) {
  const output = document.getElementById("server-log");
  if (!output) return;
  output.append(...lines.map((line) => h("div", {}, `${clock(line.ts)} ${line.text}`)));
  while (output.childElementCount > 1500) output.firstElementChild.remove();
  output.scrollTop = output.scrollHeight;
}
logListeners["server.log"].add(append);

document.addEventListener("submit", async (event) => {
  const kind = event.target.dataset.form;
  if (kind !== "practice" && kind !== "dedicated") return;
  event.preventDefault();
  const data = new FormData(event.target);
  const submit = event.target.querySelector("[type=submit]");
  const body = { name: data.get("name"), source: kind };
  if (kind === "dedicated") {
    body.password = data.get("password") || null;
    body.server = { map: data.get("map"), mode: data.get("mode"), max_players: Number(data.get("max_players")), bots: data.has("bots") };
  }
  submit.disabled = true;
  try {
    const room = await api("POST", "/sessions", body);
    if (!state.sessions.some((item) => item.id === room.id)) update({ sessions: [...state.sessions, room] });
  } catch (error) {
    toast("error", error.message);
  } finally {
    submit.disabled = false;
  }
});

defineActions({
  "start-server": (id) => api("POST", `/sessions/${id}/server/start`),
  async "close-room"(id) {
    if (await confirmDialog("Close this room?", "It disappears for everyone. A dedicated server also ends the match.", "Close room")) await api("DELETE", `/sessions/${id}`);
  },
});
