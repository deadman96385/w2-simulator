// The generated W2 Link page uses this transport exclusively. No radio access.
(() => {
  const wire = window.parent.phoneTransport;
  let current;
  window.simulatedBluetooth = {
    async requestDevice() {
      const device = new EventTarget();
      current = device;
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
                  if (uuid.slice(0, -1) !== service.slice(0, -1) || !"12345789abd".includes(key)) {
                    throw Error("Unavailable in the demo");
                  }
                  return {
                    async readValue() {
                      const data = await wire.packet(serial, key);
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
  el("pairHelp").textContent = "Connect to control the simulated watch. All transfers stay in this tab.";
  el("help").hidden = el("homePanel").hidden = el("remotePanel").hidden = el("remoteTab").hidden = true;
  el("street").value = "River Road";
  el("metres").value = 250;
  el("eta").value = "14:30";
  el("allowPhone").textContent = "Find phone";
  el("body").value = "Meet at the trailhead in 10 minutes?";
  el("title").value = "Weekend hike";
})();
