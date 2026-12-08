const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const summary = vm.runInNewContext(fs.readFileSync("sheets/summary.gs", "utf8") + "\nNEWCOIN_SUMMARY");
const r = (id, receipt, value, reverses = "") =>
  [id, "2026-12-08T12:00:00+03:00", receipt, 1, "H", "приход",
    value, 0, 0, 0, 0, value, value, "вручную", true, reverses];
const flat = result => JSON.parse(JSON.stringify(result));
let out = flat(summary([r("a", "X", 5)], [r("b", "X", 5), r("c", "Y", 2)]));
assert.deepEqual(out[1], ["H", 7, 0, ""]);
assert.equal(out[2][0], "Повтор учтён один раз");
out = flat(summary([r("a", "X", 5)], [r("b", "X", 4), r("c", "Y", 2)]));
assert.deepEqual(out[1], ["H", 2, 0, ""]);
assert.equal(out[2][0], "Конфликт");
out = flat(summary([r("a", "X", 5), r("s", "X", -5, "a")], [r("c", "Y", 2)]));
assert.deepEqual(out[1], ["H", 2, 0, ""]);
console.log("3 проверки сводки пройдены");
