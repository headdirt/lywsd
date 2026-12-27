"use strict";

// Owns partial setup as well as active notifications. Stop waits for setup to
// settle, so disconnects and failed starts cannot leave an attached listener.
class NotificationSubscription {
  constructor(changed = () => {}) {
    this.changed = changed;
    this.phase = "idle";
    this.char = null;
    this.handler = null;
    this.onStop = null;
    this.ready = null;
    this.stopping = null;
  }

  get active() { return this.phase === "active"; }
  get busy() { return this.phase !== "idle" || this.stopping !== null; }

  start(getCharacteristic, onValue, onStop = null) {
    if (this.busy) return Promise.reject(new Error("Subscription is already running"));
    this.phase = "starting";
    this.onStop = onStop;
    this.changed();
    this.ready = (async () => {
      try {
        this.char = await getCharacteristic();
        if (this.phase === "stopping") return;
        this.handler = (event) => {
          if (this.active) onValue(event.target.value);
        };
        this.char.addEventListener("characteristicvaluechanged", this.handler);
        await this.char.startNotifications();
        if (this.phase === "starting") this.phase = "active";
        this.changed();
      } catch (error) {
        await this.cleanup();
        throw error;
      }
    })();
    return this.ready;
  }

  stop() {
    if (this.stopping) return this.stopping;
    if (!this.busy) return Promise.resolve();
    this.phase = "stopping";
    this.changed();
    this.stopping = (async () => {
      try { await this.ready; } catch { /* start already reported the failure */ }
      await this.cleanup();
    })().finally(() => { this.stopping = null; this.changed(); });
    return this.stopping;
  }

  async cleanup() {
    const { char, handler, onStop } = this;
    this.char = this.handler = this.onStop = null;
    if (char && handler) char.removeEventListener("characteristicvaluechanged", handler);
    if (char) {
      try { await char.stopNotifications(); } catch { /* device may be gone */ }
    }
    this.phase = "idle";
    this.changed();
    if (onStop) onStop();
  }
}
