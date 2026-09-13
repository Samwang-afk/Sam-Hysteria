import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

test("ordinary clicks do not bootstrap or register native listeners again", () => {
  const source = readFileSync(new URL("../src/main.ts", import.meta.url), "utf8");
  const handler = ts.transpile(source.slice(source.indexOf('app.addEventListener("click"'), source.indexOf('document.addEventListener("keydown"')));
  let click, startups = 0, listeners = 0;
  const context = vm.createContext({
    app: { addEventListener: (_event, callback) => { click = callback; } },
    isTauri: () => true, listen: () => { listeners++; }, bootstrap: () => { startups++; },
  });
  vm.runInContext(handler, context);
  const event = id => ({ target: { closest: () => ({ id, dataset: {} }) } });
  click(event("unrelated"));
  click(event("unrelated"));
  assert.equal(startups, 0);
  assert.equal(listeners, 0);
  click(event("retry-startup"));
  assert.equal(startups, 1);
  assert.equal(listeners, 0);
});
