import assert from "node:assert/strict";
import test from "node:test";
import { isPremiumAccent } from "../src/node-style.ts";
import { connectionButtonDisabled } from "../src/update-policy.ts";

test("gold stays premium independently of the traffic multiplier", () => {
  assert.equal(isPremiumAccent("gold"), true);
  assert.equal(isPremiumAccent("blue"), false);
  assert.equal(isPremiumAccent("orange"), false);
});

test("mandatory updates block only a new connection", () => {
  assert.equal(connectionButtonDisabled("stopped", false, true), true);
  assert.equal(connectionButtonDisabled("connected", false, true), false);
  assert.equal(connectionButtonDisabled("stopped", false, false), false);
});
