import { api } from "../api.js";
import { clock, h } from "../dom.js";
import { scene } from "../drawings.js";
import { logListeners, update } from "../store.js";
import { button, copy, defineActions, field, hero, tag, toast } from "../ui.js";

const FIREWALL = { true: ["ok", "Rules found"], false: ["warn", "Rules missing"], null: ["", "Unknown"] };

export async function enter() {
  const lines = await api("GET", "/logs?limit=500");
  document.getElementById("app-log")?.replaceChildren();
  append(lines);
}

export function render(state) {
  const { settings, restart_required: restart } = state.settings;
  const { device, network, cs2 } = settings;
  return [
    hero("Settings", "For this PC only.", scene("settings")),
    restart ? h("div", { class: "notice warn" }, "Restart the app to use the new port.") : null,
    h("form", { class: "card", "data-form": "settings" },
      h("div", { class: "fields" },
        field("Name of this PC", h("input", { name: "device_name", maxlength: 40, required: true, value: device.name })),
        field("Network adapter", h("select", { name: "adapter" }, h("option", { value: "", selected: network.interface_mode === "auto" }, "Automatic"),
          state.network.interfaces.map((item) => h("option", { value: item.name, selected: network.interface_mode === "selected" && network.selected_interfaces.includes(item.name) }, `${item.name} (${item.ip})`))))),
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "launch", checked: cs2.launch_client_on_join }), "Open CS2 when I press Join"),
      h("div", { class: "row" }, h("button", { type: "submit", class: "primary" }, "Save"), button("Files folder", "browse-downloads"), button("CS2 server folder", "browse-server"))),
    h("div", { class: "card" }, h("div", { class: "row" }, h("h2", {}, "Windows Firewall"), tag(FIREWALL[String(state.network.firewall_rules)])),
      h("p", { class: "muted" }, "Allow Hearth once on each PC. Without it, PCs usually cannot see each other. Only devices on your local network get in."),
      state.network.firewall_rules === false ? button("Allow in Windows Firewall", "firewall", { kind: "primary" }) : null),
    h("details", { class: "card" }, h("summary", {}, "App log"),
      h("pre", { class: "console", id: "app-log", "data-static": true, tabindex: 0 }),
      h("div", { class: "row", style: "margin-top: 12px" }, button("Copy log", "copy-logs"), h("a", { href: "/docs", target: "_blank" }, "API documentation"))),
  ];
}

function append(lines) {
  const output = document.getElementById("app-log");
  if (!output) return;
  output.append(...lines.map((line) => h("div", {}, `${clock(line.ts)} ${line.level} ${line.source}: ${line.message}`)));
  while (output.childElementCount > 1000) output.firstElementChild.remove();
  output.scrollTop = output.scrollHeight;
}
logListeners.log.add(append);

document.addEventListener("submit", async (event) => {
  if (event.target.dataset.form !== "settings") return;
  event.preventDefault();
  const data = new FormData(event.target);
  const adapter = data.get("adapter");
  try {
    update({ settings: await api("PATCH", "/settings", {
      device_name: data.get("device_name"), launch_client_on_join: data.has("launch"),
      interface_mode: adapter ? "selected" : "auto", selected_interfaces: adapter ? [adapter] : [],
    }) });
    toast("success", "Saved.");
  } catch (error) {
    toast("error", error.message);
  }
});

const browse = (field) => async () => update({ settings: await api("POST", "/settings/browse", { field }) });
defineActions({
  "browse-downloads": browse("download_dir"),
  "browse-server": browse("cs2_server_dir"),
  "copy-logs": () => copy(document.getElementById("app-log").innerText, "Log copied."),
});
