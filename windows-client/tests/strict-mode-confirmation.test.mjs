import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../src/main.ts", import.meta.url), "utf8");
const setMode = ts.transpile(source.slice(source.indexOf("async function setMode("), source.indexOf("async function logout(")));

test("Strict selection returns home and waits for confirmation before changing mode", async () => {
  for (const action of ["cancel", "confirm", "failure"]) {
    const calls = [];
    let dialog, focused;
    const context = vm.createContext({
      state: { mode: "rule" }, settingsOpen: true, nodesOpen: true, lastFocus: null,
      async closeSettings() { context.settingsOpen = false; },
      openModal(options) { assert.equal(context.settingsOpen, false); dialog = options; },
      closeModal() { dialog = null; }, render() {},
      document: { getElementById: () => ({}), querySelector: selector => ({ focus() { focused = selector; } }) },
      requestAnimationFrame: callback => callback(),
      call: async (command, args) => {
        calls.push([command, args.mode]);
        if (action === "failure") throw new Error("permission denied");
        return { mode: args.mode };
      },
    });
    await vm.runInContext(`${setMode}\nsetMode("strict")`, context);
    assert.equal(context.nodesOpen, false);
    assert.equal(context.state.mode, "rule");
    assert.deepEqual(calls, []);
    assert.equal(dialog.strictWarning, true);
    assert.equal(focused, "#modal-secondary");
    if (action === "cancel") {
      dialog.onSecondary();
      assert.equal(dialog, null);
      assert.equal(context.state.mode, "rule");
      assert.deepEqual(calls, []);
    } else {
      await dialog.onPrimary();
      assert.deepEqual(calls, [["set_mode", "strict"]]);
      assert.equal(context.state.mode, action === "failure" ? "rule" : "strict");
      assert.equal(dialog?.title, action === "failure" ? "Route mode was not changed" : undefined);
    }
  }
});
