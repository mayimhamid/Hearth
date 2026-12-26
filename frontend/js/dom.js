// Small DOM helpers. Text always goes through text nodes, so names and messages from other
// computers can never inject markup.

/** Create an element: h("p", { class: "muted" }, "text", child, [more]). */
export function h(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes ?? {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === "style") node.style.cssText = value;
    else node.setAttribute(name, value === true ? "" : String(value));
  }
  append(node, children);
  return node;
}

function append(node, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) append(node, child);
    else node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

/**
 * Update `target` so its children match `next` while keeping existing nodes. Buttons therefore stay
 * clickable and inputs keep their text and focus while live data changes around them.
 * Elements with data-static manage their own content.
 */
export function morph(target, next) {
  const wanted = Array.isArray(next) ? next : [next];
  while (target.childNodes.length > wanted.length) target.lastChild.remove();
  wanted.forEach((node, index) => {
    const current = target.childNodes[index];
    if (!current) target.append(node);
    else if (!sameKind(current, node)) current.replaceWith(node);
    else if (current.nodeType === Node.TEXT_NODE) {
      if (current.data !== node.data) current.data = node.data;
    } else {
      syncAttributes(current, node);
      if (!current.hasAttribute("data-static")) morph(current, [...node.childNodes]);
    }
  });
}

function sameKind(a, b) {
  if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName) return false;
  return a.nodeType !== Node.ELEMENT_NODE || a.getAttribute("data-key") === b.getAttribute("data-key");
}

function syncAttributes(current, node) {
  // Whether a <details> is open belongs to the user once it is on the page.
  const kept = current.nodeName === "DETAILS" ? "open" : null;
  for (const { name } of [...current.attributes]) {
    if (!node.hasAttribute(name) && name !== kept) current.removeAttribute(name);
  }
  for (const { name, value } of [...node.attributes]) {
    if (name === kept) continue;
    if (current.getAttribute(name) === value) continue;
    // The content security policy blocks style attributes, but allows changes through the CSSOM.
    if (name === "style") current.style.cssText = value;
    else current.setAttribute(name, value);
  }
}

// Formatting ----------------------------------------------------------------------------------

export function bytes(value) {
  if (value < 1024) return `${value} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let index = -1;
  do { value /= 1024; index += 1; } while (value >= 1024 && index < units.length - 1);
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[index]}`;
}

export function clock(seconds) {
  return new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
