// "Refill Required" alerts: when to sound, and how to play the sound.
//
// The dashboard API returns `alerts`: the dishes at or below their refill level (30 % by
// default). This file decides WHEN the sound plays so every page behaves the same:
//   * a dish that newly enters the alert list sounds once
//   * a dish that is still in the list sounds again every `remindMs` (default 60 s) until
//     somebody presses "mute" (acknowledge) for it, so a missed beep is not missed forever
//   * a dish that leaves the list (refilled or deleted) is forgotten; if it comes back later
//     it is a NEW alert again
//   * on the first poll after the page opens, dishes already in alert sound once
// Browsers refuse to play sound until the person has clicked something on the page, so the
// page must offer an "Enable sound" button (see createSoundPlayer).

export const DEFAULT_REMIND_MS = 60_000;

export class AlertTracker {
  constructor({ remindMs = DEFAULT_REMIND_MS } = {}) {
    this.remindMs = remindMs;
    this.known = new Map(); // food_id -> {lastSoundAt, acknowledged}
  }

  /**
   * Feed the latest `alerts` array (items have food_id) and the current time in ms.
   * Returns {play, newIds, clearedIds}: `play` is true when the sound should play now.
   */
  update(alerts, nowMs) {
    const current = new Set(alerts.map((alert) => alert.food_id));
    const clearedIds = [];
    for (const id of [...this.known.keys()]) {
      if (!current.has(id)) {
        this.known.delete(id);
        clearedIds.push(id);
      }
    }

    const newIds = [];
    let play = false;
    for (const id of current) {
      let entry = this.known.get(id);
      if (!entry) {
        entry = { lastSoundAt: null, acknowledged: false };
        this.known.set(id, entry);
        newIds.push(id);
      }
      if (entry.acknowledged) continue;
      if (entry.lastSoundAt === null || nowMs - entry.lastSoundAt >= this.remindMs) {
        play = true;
      }
    }
    if (play) {
      for (const entry of this.known.values()) {
        if (!entry.acknowledged) entry.lastSoundAt = nowMs;
      }
    }
    return { play, newIds, clearedIds };
  }

  /** Mute the reminders for one dish until it leaves the alert list. */
  acknowledge(foodId) {
    const entry = this.known.get(foodId);
    if (entry) entry.acknowledged = true;
  }

  isAcknowledged(foodId) {
    const entry = this.known.get(foodId);
    return Boolean(entry && entry.acknowledged);
  }
}

/**
 * Wraps an <audio> element. `enable()` MUST be called from a click handler (the browser's
 * autoplay rule). `play()` never throws: it returns false when sound is off or blocked, so
 * the page can show "Sound is OFF - click to enable".
 */
export function createSoundPlayer(audio) {
  let enabled = false;
  return {
    get enabled() {
      return enabled;
    },
    async enable() {
      try {
        audio.muted = true;
        await audio.play();
        audio.pause();
        audio.currentTime = 0;
        audio.muted = false;
        enabled = true;
      } catch {
        audio.muted = false;
        enabled = false;
      }
      return enabled;
    },
    disable() {
      enabled = false;
      audio.pause();
    },
    async play() {
      if (!enabled) return false;
      try {
        audio.currentTime = 0;
        await audio.play();
        return true;
      } catch {
        enabled = false; // the browser blocked it: ask the person to click again
        return false;
      }
    },
  };
}
