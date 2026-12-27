const $ = selector => document.querySelector(selector);
const $$ = selector => document.querySelectorAll(selector);
const paths = {
  watch: "M19 12a7 7 0 1 1-14 0 7 7 0 0 1 14 0M8 6l1-4h6l1 4M8 18l1 4h6l1-4M12 8v4l2 1",
  link: "M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7L12 5M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7L12 19",
  phone: "M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2ZM10 18h4",
  restart: "M3 11a9 9 0 1 1 2 7M3 4v7h7",
  expand: "M9 3H3v6m12-6h6v6M3 15v6h6m12-6v6h-6",
  help: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M9 9a3 3 0 1 1 4 3c-1 .4-1 1-1 2m0 3h.01",
  circle: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0",
  square: "M6 3h12q3 0 3 3v12q0 3-3 3H6q-3 0-3-3V6q0-3 3-3Z",
  back: "M10 5 3 12l7 7M3 12h18",
  power: "M12 2v10M6 5.5a9 9 0 1 0 12 0",
  next: "m9 6 6 6-6 6",
  home: "M3 10 12 3l9 7v10H15v-7H9v7H3Z",
  apps: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  controls: "M3 6h4m5 0h9M3 18h9m5 0h4M12 6a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M17 18a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0",
  bell: "M10 20q2 3 4 0M12 2v2M4 17c3-4 2-5 2-7a6 6 0 0 1 12 0c0 2-1 3 2 7Z",
  face: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 6v6l4 2",
  settings: "m10 2-.7 2.3-2.4 1.4-2.4-.5-2 3.5 1.7 1.8v3l-1.7 1.8 2 3.5 2.4-.5 2.4 1.4L10 22h4l.7-2.3 2.4-1.4 2.4.5 2-3.5-1.7-1.8v-3l1.7-1.8-2-3.5-2.4.5-2.4-1.4L14 2ZM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0",
  message: "M4 18V6q0-2 2-2h12q2 0 2 2v10q0 2-2 2H9l-5 3ZM8 11h.01M12 11h.01M16 11h.01",
  tap: "M5 3l15 10-7 1-3 7ZM15 16l5 5",
  swipe: "M2 12h20M7 7l-5 5 5 5m10-10 5 5-5 5",
  hold: "M17 10a7 7 0 1 0-11 3M10 15V8a2 2 0 0 1 4 0v5l5 1q3 1 2 5l-1 3h-9l-5-5q0-3 4-2Z",
  close: "m5 5 14 14M5 19 19 5",
};
for (const icon of $$("[data-icon]")) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS(svg.namespaceURI, "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", paths[icon.dataset.icon]);
  svg.append(path);
  icon.replaceWith(svg);
}

const canvas = $("canvas");
const ctx = canvas.getContext("2d", {alpha: false});
const worker = new Worker("worker.js");
let apps = [];
let toastTimer;
let contact;

function toast(text) {
  clearTimeout(toastTimer);
  $("#toast").textContent = text;
  $("#toast").hidden = false;
  toastTimer = setTimeout(() => $("#toast").hidden = true, 3500);
}

function send(kind, value) {
  if (!$("fieldset").disabled) worker.postMessage({kind, value});
}

function failed(text) {
  $("#boot").hidden = false;
  $("#boot span").style.animation = "none";
  $("#progress").textContent = text;
  $("#status").textContent = "Stopped";
  $("#status").className = "";
  $("fieldset").disabled = true;
  for (const tab of $$("[data-client]")) tab.disabled = true;
}

worker.onerror = () => failed("Couldn’t load the simulator. Try restarting.");
worker.onmessage = ({data}) => {
  if (data.error) {
    if (data.recoverable) {
      toast(data.error);
      send("open", "home");
    } else failed(data.error);
  }
  if (data.message) $("#progress").textContent = data.message;
  if (data.apps) apps = data.apps.sort((a, b) => a[1].localeCompare(b[1]));
  if (!data.frame) return;
  const pixels = new Uint8ClampedArray(data.frame.buffer, data.frame.byteOffset, data.frame.byteLength);
  ctx.putImageData(new ImageData(pixels, 400, 400), 0, 0);
  const light = data.dimmed ? 0.35 : 0.5 + data.light / 100;
  canvas.style.filter = light === 1 ? "" : "brightness(" + light + ")";
  canvas.dataset.page = data.page;
  const title = apps.find(([key]) => key === data.page)?.[1] || data.page;
  canvas.setAttribute("aria-label", "Watch display, " + title);
  $("#boot").hidden = true;
  if ($("fieldset").disabled) {
    $("fieldset").disabled = false;
    for (const tab of $$("[data-client]")) tab.disabled = false;
  }
  $("#status").textContent = data.dimmed ? "Dimmed" : "Running";
  $("#status").className = data.dimmed ? "" : "live";
  for (const button of $$("[data-open]")) {
    button.setAttribute("aria-current", String(button.dataset.open === data.page && !data.dimmed));
  }
};

// Only the starting point has to be inside the aperture. Like the touch driver,
// invalidate a stationary hold after 26 logical pixels, even if it moves back.
function point(event) {
  const box = canvas.getBoundingClientRect();
  return [event.clientX - box.left, event.clientY - box.top].map(
    v => Math.max(0, Math.min(399, Math.floor(v * 400 / box.width))));
}
canvas.onpointerdown = event => {
  if (contact || event.button !== 0 || $("fieldset").disabled) return;
  const start = point(event);
  if ($(".device").dataset.shape === "circle" && Math.hypot(start[0]-200, start[1]-200) > 200) return;
  canvas.setPointerCapture(event.pointerId);
  contact = {id: event.pointerId, start, time: event.timeStamp};
  send("contact", start);
};
canvas.onpointermove = event => {
  if (contact?.id !== event.pointerId || contact.moved) return;
  if (point(event).some((v, i) => Math.abs(v - contact.start[i]) >= 26)) {
    contact.moved = true;
    send("contact", null);
  }
};
canvas.onpointerup = event => {
  if (contact?.id !== event.pointerId) return;
  send("gesture", [...contact.start, ...point(event), (event.timeStamp - contact.time) / 1000]);
  contact = null;
};
canvas.onlostpointercapture = canvas.onpointercancel = event => {
  if (contact?.id === event.pointerId) {
    contact = null;
    send("contact", null);
  }
};
canvas.oncontextmenu = event => event.preventDefault();

function openPage(page) {
  send("open", page);
  canvas.scrollIntoView({block: "nearest"});
}
for (const button of $$("[data-open]")) button.onclick = () => openPage(button.dataset.open);
for (const button of $$("[data-key]")) button.onclick = () => send("key", button.dataset.key);
for (const button of $$("button[data-shape]")) {
  button.onclick = () => {
    if (button.getAttribute("aria-pressed") === "true") return;
    $(".device").dataset.shape = button.dataset.shape;
    for (const other of $$("button[data-shape]")) other.setAttribute("aria-pressed", String(button === other));
    send("shape", button.dataset.shape);
  };
}
$("#notify").onclick = () => {
  send("notify");
  canvas.scrollIntoView({block: "nearest"});
};
$("#restart").onclick = () => location.reload();
$("#help").onclick = () => $("#about").showModal();
$("#expand").hidden = !document.fullscreenEnabled;
$("#expand").onclick = async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else await document.documentElement.requestFullscreen();
};
document.onfullscreenchange = () => {
  const label = document.fullscreenElement ? "Exit full screen" : "Full screen";
  $("#expand").title = label;
  $("#expand").setAttribute("aria-label", label);
};

function filterApps() {
  const query = $("input").value.trim().toLowerCase();
  const results = $("#results");
  results.replaceChildren();
  for (const [key, title] of apps) {
    if (!title.toLowerCase().includes(query)) continue;
    const button = document.createElement("button");
    button.textContent = title;
    button.onclick = () => {
      $("#catalog").close();
      openPage(key);
    };
    results.append(button);
  }
  if (!results.childElementCount) results.textContent = "No matching apps";
  results.scrollTop = 0;
}
$("#browse").onclick = () => {
  $("input").value = "";
  filterApps();
  $("#catalog").showModal();
};
$("input").oninput = filterApps;
$("input").onkeydown = event => {
  if (event.key === "Enter") $("#results button")?.click();
};
for (const button of $$("[data-close]")) button.onclick = () => button.closest("dialog").close();
const swipes = {ArrowLeft: [80,200], ArrowRight: [320,200], ArrowDown: [200,320], ArrowUp: [200,80]};
document.addEventListener("keydown", event => {
  if (event.repeat || event.defaultPrevented || event.target.matches("input,textarea,select") || $("dialog[open]") ||
      event.ctrlKey || event.metaKey || event.altKey || contact) return;
  if (event.key === "Escape") send("key", "back");
  else if (event.key.toLowerCase() === "p") send("key", "power");
  else if (Object.hasOwn(swipes, event.key)) {
    send("gesture", [200, 200, ...swipes[event.key], 0.2]);
  } else return;
  event.preventDefault();
});
