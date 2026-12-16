// Safe DOM building. Text is ALWAYS inserted with textContent, never as HTML, so a dish name
// like <img src=x onerror=alert(1)> is shown as plain text and cannot run. Do not use
// innerHTML / insertAdjacentHTML / document.write anywhere in the pages.

/** el("td", {class: "num"}, "text", otherNode) */
export function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on") || name === "style") {
      throw new TypeError("Use addEventListener and CSS classes, not inline handlers or styles.");
    }
    node.setAttribute(name, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** Replace all children of `parent`. */
export function setChildren(parent, ...children) {
  parent.replaceChildren(...children.filter((child) => child !== null && child !== undefined));
}

/** "2026-11-29T12:00:00.000Z" -> "2026/11/29 21:00" in the browser's local time (Tokyo). */
export function formatTime(isoText) {
  if (!isoText) return "-";
  const date = new Date(isoText);
  if (Number.isNaN(date.getTime())) return "-";
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** 25.5 -> "25.5 %", null -> "-". */
export function formatPercent(value) {
  return value === null || value === undefined ? "-" : `${value} %`;
}

/** 1234.5 -> "1,234.5 g", null -> "-". */
export function formatGrams(value) {
  return value === null || value === undefined ? "-" : `${Number(value).toLocaleString("en-US")} g`;
}

export const STATUS_LABELS = {
  normal: "Normal",
  low: "Low",
  refill_required: "Refill Required",
  no_data: "No data",
};
