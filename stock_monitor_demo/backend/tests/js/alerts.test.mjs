import assert from "node:assert/strict";
import { test } from "node:test";
import { AlertTracker, createSoundPlayer, DEFAULT_REMIND_MS } from "../../app/static/js/alerts.js";

const alert = (id) => ({ food_id: id, name: `Dish ${id}`, remaining_percent: 25 });

test("no alerts means no sound", () => {
  const tracker = new AlertTracker();
  assert.deepEqual(tracker.update([], 0), { play: false, newIds: [], clearedIds: [] });
});

test("a dish that newly needs a refill sounds once", () => {
  const tracker = new AlertTracker();
  const first = tracker.update([alert(1)], 0);
  assert.deepEqual([first.play, first.newIds], [true, [1]]);
  assert.equal(tracker.update([alert(1)], 5000).play, false);
  assert.equal(tracker.update([alert(1)], 30_000).play, false);
});

test("alerts that exist when the page first opens still sound once", () => {
  const tracker = new AlertTracker();
  assert.equal(tracker.update([alert(1), alert(2)], 1000).play, true);
});

test("an unacknowledged alert reminds every minute", () => {
  const tracker = new AlertTracker();
  tracker.update([alert(1)], 0);
  assert.equal(tracker.update([alert(1)], DEFAULT_REMIND_MS - 1).play, false);
  assert.equal(tracker.update([alert(1)], DEFAULT_REMIND_MS).play, true);
  assert.equal(tracker.update([alert(1)], DEFAULT_REMIND_MS + 5000).play, false);
  assert.equal(tracker.update([alert(1)], 2 * DEFAULT_REMIND_MS).play, true);
});

test("the reminder interval can be changed", () => {
  const tracker = new AlertTracker({ remindMs: 10_000 });
  tracker.update([alert(1)], 0);
  assert.equal(tracker.update([alert(1)], 10_000).play, true);
});

test("muting a dish stops its reminders but a second dish still sounds", () => {
  const tracker = new AlertTracker();
  tracker.update([alert(1)], 0);
  tracker.acknowledge(1);
  assert.equal(tracker.isAcknowledged(1), true);
  assert.equal(tracker.update([alert(1)], 10 * DEFAULT_REMIND_MS).play, false);
  const second = tracker.update([alert(1), alert(2)], 10 * DEFAULT_REMIND_MS + 1);
  assert.deepEqual([second.play, second.newIds], [true, [2]]);
});

test("a refilled dish is forgotten, and if it runs low again it is a new alert", () => {
  const tracker = new AlertTracker();
  tracker.update([alert(1)], 0);
  tracker.acknowledge(1);
  const cleared = tracker.update([], 1000);
  assert.deepEqual(cleared.clearedIds, [1]);
  assert.equal(tracker.isAcknowledged(1), false);
  const again = tracker.update([alert(1)], 2000);
  assert.deepEqual([again.play, again.newIds], [true, [1]]);
});

test("acknowledging an unknown dish is harmless", () => {
  const tracker = new AlertTracker();
  tracker.acknowledge(99);
  assert.equal(tracker.isAcknowledged(99), false);
});

// ---- sound player -------------------------------------------------------------------------
function fakeAudio({ allow = true } = {}) {
  return {
    muted: false, currentTime: 5, plays: 0, pauses: 0,
    async play() { if (!allow) { const e = new Error("blocked"); e.name = "NotAllowedError"; throw e; } this.plays += 1; },
    pause() { this.pauses += 1; },
  };
}

test("sound stays off until enable() succeeds from a click", async () => {
  const audio = fakeAudio();
  const player = createSoundPlayer(audio);
  assert.equal(await player.play(), false);
  assert.equal(audio.plays, 0);
  assert.equal(await player.enable(), true);
  assert.equal(audio.muted, false);
  assert.equal(await player.play(), true);
  assert.equal(audio.currentTime, 0);
});

test("a blocked browser leaves the player off and play() never throws", async () => {
  const audio = fakeAudio({ allow: false });
  const player = createSoundPlayer(audio);
  assert.equal(await player.enable(), false);
  assert.equal(player.enabled, false);
  assert.equal(await player.play(), false);
});

test("if the browser later blocks playback the player turns itself off so the page can ask again", async () => {
  const audio = fakeAudio();
  const player = createSoundPlayer(audio);
  await player.enable();
  audio.play = async () => { throw new Error("blocked"); };
  assert.equal(await player.play(), false);
  assert.equal(player.enabled, false);
});

test("disable() turns the sound off", async () => {
  const player = createSoundPlayer(fakeAudio());
  await player.enable();
  player.disable();
  assert.equal(player.enabled, false);
  assert.equal(await player.play(), false);
});
