// The generated W2 Link page uses this transport exclusively. No radio access.
(() => {
  const wire = window.parent.phoneTransport;
  const firstRead = new Map();
  let current;
  window.simulatedBluetooth = {
    async requestDevice() {
      const device = new EventTarget();
      current = device;
      firstRead.clear();
      device.name = "W2";
      device.id = "browser-watch";
      device.gatt = {
        connected: false,
        async connect() {
          const serial = await wire.connect("w2");
          this.connected = true;
          return {
            async getPrimaryService(service) {
              return {
                async getCharacteristic(uuid) {
                  const key = uuid.slice(-1);
                  if (uuid.slice(0, -1) !== service.slice(0, -1) || !"12345789ab".includes(key)) {
                    throw Error("Unavailable in the demo");
                  }
                  return {
                    async readValue() {
                      const start = firstRead.get(key);
                      firstRead.delete(key);
                      const data = await wire.packet(serial, key, undefined, start);
                      return new DataView(Uint8Array.from(data).buffer);
                    },
                    async writeValueWithResponse(data) {
                      await wire.packet(serial, key, Array.from(new Uint8Array(
                        data.buffer || data, data.byteOffset || 0, data.byteLength)));
                    }
                  };
                }
              };
            }
          };
        },
        disconnect() {
          if (this.connected) wire.disconnect();
          this.connected = false;
        }
      };
      return device;
    }
  };
  window.disconnected = () => {
    if (current?.gatt.connected) {
      current.gatt.connected = false;
      current.dispatchEvent(new Event("gattserverdisconnected"));
    }
  };
  window.hidePreview = () => {
    if (shotJob) clearShot("Preview cleared.");
  };
  const el = id => document.getElementById(id);
  // One user action may produce hundreds of reads. Start the watch side only once.
  function begin(id, key, option = () => "start") {
    el(id).addEventListener("click", () => firstRead.set(key, option()), true);
  }
  begin("appLoad", "9");
  begin("designLoad", "8", () => el("sectionChoice").value);
  begin("receiveShot", "7");
  begin("receiveBackup", "a", () => el("backupChoice").value);
  begin("locate", "5");
  begin("offer", "3");

  // Adapt the hardware client's prompts and shortcuts only inside this demo.
  document.querySelector("main > p").textContent =
    "Connect to control the simulated watch directly. All transfers stay in this tab.";
  function instructions(id, text) {
    const paragraphs = el(id).closest("details").querySelectorAll(":scope > p");
    paragraphs.forEach((p, i) => {
      if (i) p.remove();
      else p.textContent = text;
    });
  }
  instructions("appLoad", "Choose an app to launch it on W2.");
  instructions("receiveShot", "View the clock and public menus for two minutes. Private screens end live view.");
  instructions("designLoad", "Load a section, edit it and apply the changes directly to the simulated watch.");
  instructions("receiveBackup", "Save a plain text copy of the selected demo data.");
  instructions("mirrorForm", "Leave the code blank to create an alert. Use its code to update or clear it.");
  instructions("directions", "Send a turn to W2. Update the distance or end directions here.");
  instructions("locate", "Find either device. Stop the alert here or let it end after 12 seconds.");
  instructions("snapshot", "Show a clock comparison on W2 without changing either clock.");
  instructions("offer", "Send one file at a time to temporary watch storage. Use a unique name and keep this page open.");
  el("designForm").querySelector("details p").textContent =
    "Save a JSON preset or load one for the selected section.";
  el("designSend").textContent = "Apply to watch";
  el("allowPhone").textContent = "Find phone";
  el("street").value = "River Road";
  el("metres").value = 250;
  el("eta").value = "14:30";

  function choices(button, id, label, items) {
    const field = document.createElement("label");
    field.textContent = label;
    const select = document.createElement("select");
    select.id = id;
    for (const [value, name] of items) select.add(new Option(name, value));
    field.append(select);
    el(button).before(field);
    select.onchange = () => {
      if (id === "backupChoice" && backupJob) clearBackup("Changing section…");
      el(button).click();
    };
  }
  choices("designLoad", "sectionChoice", "Settings section", [
    [1, "Watch face"], [2, "Intervals"], [3, "Face + intervals"], [4, "Display & keys"],
    [8, "Alerts & touch"], [16, "Daily routines"], [32, "Inbox & privacy"]
  ]);
  choices("receiveBackup", "backupChoice", "Backup section",
    ["Preferences", "Contacts", "Calendar"].map(name => [name, name]));
  document.addEventListener("DOMContentLoaded", () => {
    for (const [shortcut, action] of Object.entries({
      goApps: "appLoad", goLive: "receiveShot", goSettings: "designLoad", goBackup: "receiveBackup"
    })) {
      el(shortcut).addEventListener("click", () => {
        if (appGrant) leaveApps();
        if (shotJob && action !== "receiveShot") clearShot("Preview cleared.");
        el(action).click();
      });
    }
  });
  const receipt = document.createElement("output");
  document.querySelector("#message").append(receipt);
  document.querySelector("#body").value = "Meet at the trailhead in 10 minutes?";
  document.querySelector("#title").value = "Weekend hike";
  const button = document.querySelector("#connect");
  button.addEventListener("click", () => { button.disabled = true; });
  new MutationObserver(() => {
    const status = document.querySelector("#state").textContent;
    button.disabled = status.startsWith("Waiting");
    receipt.textContent = current?.gatt.connected && status !== "Connected" ? status : "";
  }).observe(document.querySelector("#state"), {childList: true});
})();
