// A single worker holds both the Python shell and its in-memory home.
let watch;
let timer;
let phone;
let lastState;

async function boot() {
  const stage = message => postMessage({message});
  stage("Loading simulator…");
  importScripts("./pyodide.js");
  const base = new URL("./", location.href).href;
  const bundle = fetch("watch.zip").then(response => {
    if (!response.ok) throw Error("Missing watch.zip");
    return response.arrayBuffer();
  });
  const packages = await (await fetch("packages.json")).json();
  const py = await loadPyodide({indexURL: base, packages});
  stage("Starting watch…");
  py.FS.mkdir("/watch");
  py.FS.chdir("/watch");
  py.unpackArchive(await bundle, "zip");
  py.runPython("from simulator import watch, apps\nfrom phone import Phone\nphone = Phone(watch)");
  watch = py.globals.get("watch");
  phone = py.globals.get("phone");
  const apps = py.globals.get("apps");
  postMessage({apps: apps.toJs()});
  apps.destroy();
  update({kind: "tick"});
  self.onmessage = ({data}) => data.request ? exchange(data) : update(data);
}

async function exchange({request, op, profile, serial, key, bytes, start}) {
  try {
    let value;
    if (op === "connect") value = await phone.connect(profile);
    else if (op === "disconnect") phone.disconnect();
    else value = JSON.parse(phone.exchange(serial, key, bytes == null ? undefined : JSON.stringify(bytes), start));
    postMessage({request, value});
  } catch (error) {
    // The watch reports permission changes and rejected packets as D-Bus errors.
    const reason = error.message.trim().split("\n").pop().split(": ").pop();
    postMessage({request, rejected: reason});
  }
  if (op !== "packet") update({kind: "tick"});
}

function update({kind, value}) {
  clearTimeout(timer);
  try {
    const result = watch.handle(kind, value);
    const state = phone.state;
    if (state !== lastState) {
      postMessage({phone: JSON.parse(state)});
      lastState = state;
    }
    const command = phone.take_command();
    if (command != null) postMessage({command});
    if (result) {
      const frame = result.toJs();
      result.destroy();
      postMessage({frame, page: watch.page, dimmed: watch.dimmed, light: watch.backlight}, [frame.buffer]);
    }
    timer = setTimeout(() => update({kind: "tick"}), watch.delay);
  } catch (error) {
    console.error(error);
    if (kind === "open" && value === "home") {
      postMessage({error: "Watch stopped. Restart to try again."});
    } else {
      postMessage({error: "This action is unavailable in the simulator.", recoverable: true});
    }
  }
}

boot().catch(error => {
  console.error(error);
  postMessage({error: "Couldn’t start the watch. Restart to try again."});
});
