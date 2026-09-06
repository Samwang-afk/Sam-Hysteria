import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../src/main.ts", import.meta.url), "utf8");
const selectNode = ts.transpile(source.slice(source.indexOf("async function selectNode("), source.indexOf("async function startConnection(")));

test("macOS switches through the backend without disconnecting or reconnecting twice", async () => {
  for (const platform of ["MacIntel", "Win32"]) {
    for (const failed of [false, true]) {
      const calls = [];
      const context = vm.createContext({
        navigator: { platform }, localAction: null, operation: 0, nodesOpen: true,
        state: { status: "connected" }, exitMotion: Promise.resolve(),
        document: { getElementById: () => ({ inert: false }) },
        render() {}, openModal() {}, closeModal() {}, openNodes() {}, syncConnectionMotion() {},
        requestAnimationFrame: callback => callback(),
        startConnection: async () => { calls.push("connect"); },
        call: async command => {
          calls.push(command);
          if (command === "select_node" && failed) throw new Error("switch failed");
          return { status: platform === "MacIntel" ? "connected" : "stopped" };
        },
      });
      await vm.runInContext(`${selectNode}\nselectNode("new-node", true)`, context);
      assert.deepEqual(calls, platform === "MacIntel"
        ? failed ? ["select_node", "get_state"] : ["select_node"]
        : failed ? ["disconnect", "select_node", "get_state"] : ["disconnect", "select_node", "connect"]);
      assert.equal(context.localAction, null);
    }
  }
});
