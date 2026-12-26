// Shell: menu, banners, first run and page rendering.

import { api } from "./api.js";
import { bytes, h, morph } from "./dom.js";
import { glyph } from "./drawings.js";
import { connect, onChange, state, update } from "./store.js";
import { button, field, openForm, startActions, toast } from "./ui.js";
import * as connectPage from "./pages/connect.js";
import { boxes, guide } from "./status.js";
import * as files from "./pages/files.js";
import * as host from "./pages/host.js";
import * as settings from "./pages/settings.js";

const PAGES = [["connect", "Connect", connectPage], ["host", "Host", host], ["files", "Files", files], ["settings", "Settings", settings]];
let current = null;
let introduced = false;

const offers = () => state.files.transfers.filter((t) => t.direction === "incoming" && t.state === "waiting_approval");

function render() {
  const [id, , page] = PAGES.find(([key]) => location.hash === `#/${key}`) ?? PAGES[0];
  const place = PAGES.findIndex(([key]) => key === id);
  morph(document.getElementById("nav"), [h("span", { class: "pill", style: `transform: translateX(${place * 100}%)` }), ...PAGES.map(([key, label]) => {
    const count = key === "files" ? offers().length : 0;
    return h("a", { href: `#/${key}`, "aria-current": key === id ? "page" : null, title: label }, glyph(key), h("span", {}, label), count ? h("span", { class: "count" }, count) : null);
  })]);
  const root = document.getElementById("page");
  if (!state.loaded) return morph(root, h("div", { class: "page" }, "Connecting to the app"));
  morph(document.getElementById("tools"), boxes(state));
  morph(document.getElementById("guide"), guide(state));
  morph(document.getElementById("banner"), banners());
  const entering = current !== id;
  if (entering) root.replaceChildren();
  current = id;
  morph(root, h("div", { class: "page", "data-key": id }, page.render(state)));
  page.rendered?.(state);
  if (entering) {
    window.scrollTo(0, 0);
    page.enter?.().catch((error) => toast("error", error.message));
  }
  if (!introduced && !state.settings.settings.first_run_completed) firstRun();
}

function banners() {
  const items = [];
  if (!state.online) items.push(h("div", { class: "notice bad" }, "The app is not responding. What you see may be out of date."));
  for (const offer of offers()) {
    items.push(h("div", { class: "notice offer", "data-key": offer.id },
      h("div", { class: "grow" }, h("strong", {}, offer.device_name), " wants to send ", h("bdi", {}, offer.title), ` (${bytes(offer.total_bytes)}).`),
      button("Accept", "accept-files", { id: offer.id, kind: "primary" }), button("Decline", "reject-files", { id: offer.id })));
  }
  for (const device of state.devices.filter((item) => item.state === "unreachable")) {
    items.push(h("div", { class: "notice warn", "data-key": device.device_id }, `${device.name} was found but does not answer. Run setup_firewall.bat on that PC.`));
  }
  return items;
}

function firstRun() {
  introduced = true;
  openForm([h("h2", {}, "What should others call you?"), h("p", { class: "muted" }, "Everyone on your network sees this name."),
    field("Name", h("input", { name: "device_name", value: state.device.name, maxlength: 40, required: true, autofocus: true }))],
  "Start", async (data) => update({ settings: await api("PATCH", "/settings", { device_name: data.get("device_name"), first_run_completed: true }) }));
}

window.addEventListener("hashchange", () => { render(); document.getElementById("page").focus(); });
onChange(render);
startActions(render);
render();
connect();
