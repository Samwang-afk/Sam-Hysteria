import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../src/main.ts", import.meta.url), "utf8");
const setter = ts.transpile(source.slice(source.indexOf("async function setMacPreference("), source.indexOf("function renderModal(")));

test("macOS toggles persist only a successful native result and unlock on failure", async () => {
  for (const name of ["showDock", "launchAtLogin"]) {
    for (const fail of [false, true]) {
      const previous = { showDock: true, launchAtLogin: false };
      const context = vm.createContext({
        macPreferences: previous, macPreferencesBusy: false, macPreferencesError: "",
        render() {}, document: { querySelector: () => ({ focus() {} }) },
        async call(command, args) {
          assert.equal(command, "set_macos_preference");
          assert.equal(args.name, name);
          assert.equal(context.macPreferencesBusy, true);
          assert.equal(context.macPreferences, previous);
          if (fail) throw new Error("OS setting rejected");
          return { ...previous, [args.name]: args.enabled };
        },
      });
      await vm.runInContext(`${setter}\nsetMacPreference("${name}", ${!previous[name]})`, context);
      assert.equal(context.macPreferences[name], fail ? previous[name] : !previous[name]);
      assert.equal(context.macPreferencesBusy, false);
      assert.equal(context.macPreferencesError, fail ? "Error: OS setting rejected" : "");
    }
  }
});
