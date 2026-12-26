import { api } from "../api.js";
import { bytes, h } from "../dom.js";
import { scene } from "../drawings.js";
import { state, update } from "../store.js";
import { button, defineActions, hero, progress, tag, toast } from "../ui.js";

const STATES = {
  waiting_approval: ["busy", "Waiting for approval"], transferring: ["busy", "Transferring"], interrupted: ["warn", "Interrupted, resuming"],
  completed: ["ok", "Verified"], rejected: ["bad", "Declined"], cancelled: ["", "Cancelled"], expired: ["", "Expired"], failed: ["bad", "Failed"],
};
const ACTIVE = ["waiting_approval", "transferring", "interrupted"];

export function render(state) {
  const targets = state.devices.filter((device) => device.state === "connected");
  const { selection } = state;
  return [
    hero("Files", "Straight from this PC to another. The receiver has to accept.",
      scene("files", { on: targets.length, moving: state.files.transfers.some((item) => item.state === "transferring") }),
      [[targets.length, targets.length === 1 ? "PC online" : "PCs online"], [state.files.received.length, "Received"]]),
    h("div", { class: "card" },
      h("div", { class: "row" }, button("Choose files", "choose-files"), button("Choose folder", "choose-folder"),
        selection ? h("span", {}, h("bdi", {}, selection.title), h("span", { class: "muted" }, `  (${bytes(selection.total_bytes)})`)) : h("span", { class: "muted" }, "Nothing chosen")),
      targets.length
        ? h("div", { class: "row" }, h("select", { id: "send-target", "aria-label": "Receiver", style: "width: auto; min-width: 220px" }, targets.map((device) => h("option", { value: device.device_id, "data-key": device.device_id }, device.name))),
            button("Send", "send-files", { kind: "primary", disabled: !selection }))
        : h("p", { class: "muted" }, "No other PC is connected.")),
    state.files.transfers.length ? h("div", { class: "card" }, h("h2", {}, "Transfers"), h("div", { class: "list" }, state.files.transfers.map(item))) : null,
    h("div", { class: "row" }, h("span", { class: "muted small" }, "Saved in ", h("bdi", {}, state.files.download_dir)), button("Open folder", "open-folder", { kind: "quiet" })),
  ];
}

function item(transfer) {
  const incoming = transfer.direction === "incoming";
  const speed = transfer.bytes_per_second > 0 ? `  ·  ${bytes(transfer.bytes_per_second)}/s` : "";
  return h("div", { class: "room", "data-key": transfer.id },
    h("div", { class: "stack" }, h("bdi", { class: "ellipsis" }, transfer.title),
      h("div", { class: "row" }, tag(STATES[transfer.state]), h("span", { class: "muted small" }, `${incoming ? "From" : "To"} ${transfer.device_name}  ·  ${bytes(transfer.transferred_bytes)} of ${bytes(transfer.total_bytes)}${speed}`))),
    h("div", { class: "row" },
      transfer.state === "waiting_approval" && incoming
        ? [button("Accept", "accept-files", { id: transfer.id, kind: "primary" }), button("Decline", "reject-files", { id: transfer.id })]
        : ACTIVE.includes(transfer.state) ? button("Cancel", "cancel-transfer", { id: transfer.id }) : null,
      transfer.can_retry ? button("Send again", "retry-transfer", { id: transfer.id }) : null),
    ACTIVE.includes(transfer.state) ? h("div", { class: "wide" }, progress(transfer)) : null);
}

const act = (path) => (id) => api("POST", `/files/${path.replace("{id}", id)}`);
async function choose(kind) {
  const selection = await api("POST", "/files/select", { kind });
  if (selection.selection_id) update({ selection });
}

defineActions({
  "choose-files": () => choose("files"),
  "choose-folder": () => choose("folder"),
  async "send-files"() {
    const { transfer } = await api("POST", "/files/send", { device_id: document.getElementById("send-target").value, selection_id: state.selection.selection_id });
    update({ selection: null });
    toast("info", `Waiting for ${transfer.device_name} to accept.`);
  },
  "accept-files": act("offers/{id}/accept"),
  "reject-files": act("offers/{id}/reject"),
  "cancel-transfer": act("transfers/{id}/cancel"),
  "retry-transfer": act("transfers/{id}/retry"),
  "open-folder": () => api("POST", "/files/open-folder"),
});
