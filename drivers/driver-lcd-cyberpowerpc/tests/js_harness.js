"use strict";
// Test helper (run by test_module.py with node, when it is installed). Loads the given QML library
// scripts into one fresh context, evaluates the code read from stdin in that same context and prints
// the result as JSON. Nothing here touches the network, the disk (besides the given scripts) or the
// process environment.
const fs = require("fs");
const vm = require("vm");

const context = vm.createContext({});
// Each library is a separate scope in QML; here the one under test is wrapped in its own namespace.
for (const argument of process.argv.slice(2)) {
    const separator = argument.indexOf("=");
    const name = argument.slice(0, separator);
    const source = fs.readFileSync(argument.slice(separator + 1), "utf8").replace(/^\.pragma library\s*$/m, "");
    vm.runInContext(`var ${name} = (function () {\n${source}\nreturn {${exportsOf(source)}};\n})();`, context);
}

// Top-level function names of a library script, so the namespace exposes what QML imports expose.
function exportsOf(source) {
    const names = [...source.matchAll(/^function (\w+)\(/gm)].map((match) => match[1]);
    return names.join(", ");
}

const code = fs.readFileSync(0, "utf8");
process.stdout.write(JSON.stringify(vm.runInContext(code, context)));
