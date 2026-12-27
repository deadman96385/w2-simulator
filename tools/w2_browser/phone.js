// Keep the simulated Android clients on one local transport, separate from browser Bluetooth.
const requests = new Map();
let nextRequest = 0;
let client = "w2";
let serial = 0;
let state = {};
const frame = $("#linkFrame");
const statusGB = $("#gbResult");

function request(op, params = {}) {
  const request = ++nextRequest;
  return new Promise((resolve, reject) => {
    requests.set(request, {resolve, reject});
    worker.postMessage({request, op, ...params});
  });
}

const wire = window.phoneTransport = {
  connect: profile => request("connect", {profile}),
  disconnect: () => request("disconnect"),
  packet: (serial, key, bytes, start) => request("packet", {serial, key, bytes, start}),
};

function renderPhone(next) {
  const wasConnected = state.connected;
  state = next;
  for (const tab of $$("[data-client]")) {
    tab.classList.toggle("connected", next.connected && next.profile === tab.dataset.client);
  }
  if (!next.connected) {
    if (wasConnected && client === "gb") statusGB.textContent = "Sharing stopped.";
    frame.contentWindow?.disconnected?.();
    serial = 0;
    $("#gbBattery").textContent = "";
    $("#gbConnect").textContent = "Connect to W2";
    $("#gbState").textContent = "Disconnected";
    $("#gbActions").disabled = true;
    $("#gbRemove").disabled = true;
    $("#gbCall").textContent = "Incoming call";
    $("#gbFind").textContent = "Find watch";
    playing = false;
    callId = lastAlert = null;
    trackLabel();
  } else if (next.profile === "gb") {
    $("#gbFind").textContent = next.ringing ? "Stop ringing" : "Find watch";
  }
}

worker.addEventListener("message", ({data}) => {
  if (data.phone) renderPhone(data.phone);
  if (data.command != null && serial) {
    media(data.command).catch(error => statusGB.textContent = error.message);
  }
  if (!data.request) return;
  const pending = requests.get(data.request);
  requests.delete(data.request);
  if (data.rejected) pending.reject(Error(data.rejected));
  else pending.resolve(data.value);
});

function showClient(next) {
  client = next;
  if (next === "w2" && !frame.src) frame.src = "link.html";
  frame.hidden = next !== "w2";
  $("#gadget").hidden = next !== "gb";
  const select = $("#watchPage");
  select.replaceChildren(new Option("Open on watch…", ""));
  for (const [key, title] of apps) {
    select.add(new Option(title, key));
  }
}

for (const tab of $$("[data-client]")) {
  tab.onclick = async () => {
    if (tab.getAttribute("aria-pressed") === "true") return;
    const next = tab.dataset.client;
    const phone = next !== "watch";
    if (phone && next !== client) {
      await wire.disconnect();
      statusGB.textContent = "Connect to control the simulated watch directly.";
    }
    for (const button of $$("[data-client]")) button.setAttribute("aria-pressed", String(button === tab));
    $("#phone").hidden = !phone;
    $("#controls").hidden = phone;
    document.body.classList.toggle("withPhone", phone);
    if (phone) showClient(next);
    else frame.contentWindow?.hidePreview?.();
    window.scrollTo(0, 0);
  };
}
$("#phoneBack").onclick = () => send("key", "back");
$("#phoneHome").onclick = () => send("open", "home");
$("#watchPage").onchange = event => {
  if (event.target.value) send("open", event.target.value);
  event.target.selectedIndex = 0;
};
function clockLabel() {
  $(".systemBar time").textContent = new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
}
clockLabel();
setInterval(clockLabel, 15000);

// Gadgetbridge's AsteroidOS profile uses binary fields and signed notification IDs.
const utf8 = text => Array.from(new TextEncoder().encode(text));
const packet = (key, data) => wire.packet(serial, key, data);
const xml = value => value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
const removeAlert = id => packet("alert", utf8("<removed><id>" + id + "</id></removed>"));
function alertPacket(id, title, body, ring = false, key = "alert") {
  const fields = ring ? "<vb>ringtone</vb><an>Incoming call</an><ai>ios-call-outline</ai>"
                      : "<vb>normal</vb><an>Messages</an><ai>ios-chatboxes-outline</ai>";
  return packet(key, utf8("<insert><id>" + id + "</id>" + fields + "<su>" + xml(title) +
                              "</su><bo>" + xml(body) + "</bo></insert>"));
}

function action(id, fn) {
  const button = $("#" + id);
  button.onclick = async () => {
    button.disabled = true;
    try {
      statusGB.textContent = await fn();
    } catch (error) {
      statusGB.textContent = error.message;
    } finally {
      button.disabled = id === "gbRemove" && !lastAlert;
    }
  };
}
async function battery() {
  $("#gbBattery").textContent = "";
  const [level] = await packet("battery");
  $("#gbBattery").textContent = level + "%";
  return "Watch battery · " + level + "%";
}
action("gbConnect", async () => {
  if (serial) {
    await wire.disconnect();
    return "Sharing stopped.";
  }
  statusGB.textContent = "Connecting…";
  serial = await wire.connect("gb");
  $("#gbState").textContent = "Connected";
  $("#gbConnect").textContent = "Disconnect";
  $("#gbActions").disabled = false;
  await battery();
  return "Connected to W2";
});
action("gbRead", battery);
let alertId = 100;
let lastAlert;
let callId = null;
// AsteroidOSNotification identifies calls using Java String.hashCode(name + number).
function callNumberId(name, number) {
  const value = name + number;
  let id = 0;
  for (let i = 0; i < value.length; i++) id = (31 * id + value.charCodeAt(i)) | 0;
  return id;
}
action("gbSend", async () => {
  await alertPacket(++alertId, $("#gbSender").value, $("#gbText").value);
  lastAlert = alertId;
  $("#gbRemove").disabled = false;
  return "Alert sent to W2";
});
action("gbRemove", async () => {
  await removeAlert(lastAlert);
  lastAlert = null;
  return "Removal sent to W2";
});
action("gbCall", async () => {
  if (callId !== null) {
    await removeAlert(callId);
    callId = null;
    $("#gbCall").textContent = "Incoming call";
    return "Call ended";
  }
  const name = $("#gbSender").value, number = "+12025550164";
  const id = callNumberId(name, number);
  await alertPacket(id, name, number, true);
  callId = id;
  $("#gbCall").textContent = "End call";
  return "Incoming call alert sent";
});
action("gbFind", async () => {
  if (state.ringing) {
    await removeAlert(-753867268);
    return "Stop sent to W2";
  }
  await alertPacket(-753867268, "Gadgetbridge", "", true, "find");
  return "Find watch alert sent";
});
action("gbTime", async () => {
  const date = new Date();
  await packet("time", [date.getFullYear()-1900, date.getMonth(), date.getDate(),
                        date.getHours(), date.getMinutes(), date.getSeconds()]);
  return "Clock comparison opened on W2";
});
action("gbWeather", async () => {
  const words = values => values.flatMap(n => [n >> 8, n & 255]);
  await packet("00008001", utf8("Portland"));
  await packet("00008002", words([800, 801, 500]));
  await packet("00008003", words([281, 282, 279]));
  await packet("00008004", words([293, 294, 291]));
  return "Portland forecast sent to W2";
});

const tracks = ["Morning walk", "City lights", "After the rain"];
let index = 0;
let playing = false;
function trackLabel() {
  $("#track").textContent = tracks[index] + " · " + (playing ? "Playing" : "Paused");
  $("#gbPlay").textContent = playing ? "Pause" : "Play";
}
async function media(command) {
  if (command < 2) index = (index + (command ? 1 : -1) + tracks.length) % tracks.length;
  else playing = command === 2;
  await packet("00007001", utf8(tracks[index]));
  await packet("00007003", utf8("W2 Demo"));
  await packet("00007004", [Number(playing)]);
  trackLabel();
  return "Player updated";
}
trackLabel();
action("gbPlay", () => media(playing ? 3 : 2));
action("gbNext", () => media(1));
