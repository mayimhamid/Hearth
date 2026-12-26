// Shared interface pieces: actions, buttons, status labels, toasts and dialogs.

import { h } from "./dom.js";

// Actions -------------------------------------------------------------------------------------
// Buttons carry data-action and data-id. One listener handles all of them, so re-rendering never
// loses a click.

const actions = new Map();
const busy = new Set();
let rerender = () => {};

export function defineActions(map) {
  for (const [name, handler] of Object.entries(map)) actions.set(name, handler);
}

const keyOf = (action, id) => `${action}:${id ?? ""}`;

export function button(label, action, { id, kind = "", disabled = false, title } = {}) {
  const running = busy.has(keyOf(action, id));
  return h(
    "button",
    { type: "button", class: kind || null, "data-action": action, "data-id": id, disabled: disabled || running, title },
    label,
  );
}

export async function run(action, id, element) {
  const key = keyOf(action, id);
  if (busy.has(key)) return;
  busy.add(key);
  rerender();
  try {
    await actions.get(action)(id, element);
  } catch (error) {
    toast("error", error.message);
  } finally {
    busy.delete(key);
    rerender();
  }
}

export function startActions(onChange) {
  rerender = onChange;
  document.addEventListener("click", (event) => {
    const element = event.target.closest("[data-action]");
    if (element && !element.disabled) run(element.dataset.action, element.dataset.id, element);
  });
}

// Pieces ----------------------------------------------------------------------------------------

export const dot = (kind) => h("span", { class: `dot ${kind}`, "aria-hidden": "true" });
export const tag = ([kind, label], prefix = "") => h("span", { class: "tag" }, dot(kind), prefix, label);

/** The head of a page: title, one line, figures and actions on one side, its drawing on the other. */
export function hero(title, text, drawing, figures = [], actions = []) {
  return h("header", { class: "hero" },
    drawing,
    h("div", { class: "words" }, h("h1", {}, h("bdi", {}, title)), h("p", {}, text),
      figures.length || actions.length ? h("div", { class: "summary" }, figures.length ? h("ul", { class: "figures" }, figures.map(([value, name]) => h("li", {}, h("b", {}, value), name))) : null,
        actions.length ? h("div", { class: "row" }, actions) : null) : null));
}

export function progress(transfer) {
  const share = transfer.total_bytes ? transfer.transferred_bytes / transfer.total_bytes : transfer.state === "completed" ? 1 : 0;
  const kind = { completed: "ok", failed: "bad", rejected: "bad" }[transfer.state] ?? "";
  return h(
    "div",
    { class: `bar ${kind}`, role: "progressbar", "aria-label": transfer.title, "aria-valuenow": Math.round(share * 100) },
    h("i", { style: `transform: scaleX(${share.toFixed(4)})` }),
  );
}

// Toasts --------------------------------------------------------------------------------------

export function toast(level, message) {
  const kind = { success: "ok", warning: "warn", error: "bad" }[level] ?? "busy";
  const close = h("button", { type: "button", class: "quiet", "aria-label": "Dismiss" }, "✕");
  const node = h("div", { class: "toast" }, dot(kind), h("div", {}, message), close);
  close.addEventListener("click", () => node.remove());
  const container = document.getElementById("toasts");
  container.append(node);
  while (container.children.length > 4) container.firstChild.remove();
  setTimeout(() => node.remove(), level === "error" || level === "warning" ? 12_000 : 6_000);
}

export async function copy(text, done = "Copied. In CS2, press ~ and paste it.") {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const field = h("textarea", { readonly: true });
    field.value = text;
    document.body.append(field);
    field.select();
    const copied = document.execCommand("copy");
    field.remove();
    if (!copied) throw new Error("Could not copy. Select the text and press Ctrl+C.");
  }
  toast("success", done);
}

// Dialogs -------------------------------------------------------------------------------------

const dialog = () => document.getElementById("dialog");

/** Show a form. `submit` receives the form data; the dialog closes when it succeeds. */
export function openForm(content, label, submit, kind = "primary") {
  const error = h("p", { class: "error", role: "alert" });
  const cancel = h("button", { type: "button" }, "Cancel");
  const confirm = h("button", { type: "submit", class: kind }, label);
  const form = h("form", {}, content, error, h("div", { class: "actions" }, cancel, confirm));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    confirm.disabled = true;
    error.textContent = "";
    try {
      await submit(new FormData(form));
      dialog().close();
    } catch (problem) {
      error.textContent = problem.message;
      confirm.disabled = false;
    }
  });
  cancel.addEventListener("click", () => dialog().close());
  dialog().replaceChildren(form);
  dialog().showModal();
}

export function confirmDialog(title, text, label) {
  return new Promise((resolve) => {
    dialog().addEventListener("close", () => resolve(false), { once: true }); // No effect once confirmed.
    openForm([h("h2", {}, title), h("p", { class: "muted" }, text)], label, async () => resolve(true), "danger");
  });
}

export const field = (label, control) => h("label", { class: "field" }, h("span", {}, label), control);
