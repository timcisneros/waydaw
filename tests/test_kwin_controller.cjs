const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../config/kwin/waydaw-ableton-decoration.js'), 'utf8');
function signal() {
    const callbacks = [];
    return {
        connect(callback) { callbacks.push(callback); },
        emit(...args) { callbacks.forEach(callback => callback(...args)); },
        count() { return callbacks.length; },
    };
}
function window(target, optionalSignal) {
    const result = {
        normalWindow: true,
        resourceClass: target ? 'steam_proton' : 'unrelated',
        caption: target ? 'Ableton Live 12 Suite' : 'Other application',
        noBorder: true,
        frameGeometry: { x: 10, y: 10, width: 1200, height: 900 },
        maximizeMode: 0,
        fullScreen: false,
        captionChanged: signal(),
        frameGeometryChanged: signal(),
    };
    if (optionalSignal) result.noBorderChanged = signal();
    return result;
}
for (const optionalSignal of [false, true]) {
    const target = window(true, optionalSignal);
    const unrelated = window(false, optionalSignal);
    const workspace = {
        windowList: () => [target, unrelated],
        windowAdded: signal(),
        windowRemoved: signal(),
        clientArea: () => ({ x: 0, y: 0, width: 1920, height: 1080 }),
    };
    const context = vm.createContext({
        workspace,
        KWin: { MaximizeArea: 0 },
        console: { info() {}, warn() {} },
        target,
    });
    vm.runInContext(source, context);
    assert.equal(target.noBorder, false);
    assert.equal(unrelated.noBorder, true);
    assert.equal(vm.runInContext('managed.size', context), 2);
    workspace.windowAdded.emit(target);
    assert.equal(target.frameGeometryChanged.count(), 1);
    target.noBorder = true;
    if (optionalSignal) target.noBorderChanged.emit();
    else target.frameGeometryChanged.emit();
    assert.equal(target.noBorder, false);
    unrelated.frameGeometryChanged.emit();
    assert.equal(unrelated.noBorder, true);
    vm.runInContext('lastUnmax.set(target, 1); lastFloor.set(target, 1); resizeSeen.add(target); fitApplied.add(target)', context);
    workspace.windowRemoved.emit(target);
    assert.equal(vm.runInContext('managed.size', context), 1);
    for (const name of ['managed', 'lastUnmax', 'lastFloor', 'resizeSeen', 'fitApplied']) {
        assert.equal(vm.runInContext(`${name}.has(target)`, context), false);
    }
}
console.log('KWin compatibility checks passed with and without noBorderChanged.');

const startupSource = fs.readFileSync(path.join(__dirname, '../config/kwin/waydaw-fl-startup.js'), 'utf8');
const added = signal();
const timers = [];
const calls = [];
const startupWindow = (caption, overrides = {}) => ({
    managed: true,
    pid: 234,
    resourceClass: 'fl64.exe',
    caption,
    opacity: 0.85,
    ...overrides,
});
let now = 100;
const startupContext = {
    workspace: { windowAdded: added }, targetPid: 234,
    targetBus: ':1.42', scriptName: 'waydaw-fl-test', nativeStartup: false,
    console: { info() {} }, Date: { now: () => now },
    QTimer: class {
        constructor() {
            this.timeout = signal();
            timers.push(this);
        }
        start(interval) { this.interval = interval; }
        stop() { this.interval = undefined; }
    },
    callDBus(...args) { calls.push(args); },
};
vm.runInNewContext(startupSource, startupContext);
for (const unrelated of [
    startupWindow('FL Studio', { pid: 235 }),
    startupWindow('FL Studio', { resourceClass: 'steam_proton' }),
    startupWindow('FL Studio', { managed: false }),
    startupWindow('FL Studio is in trial mode.'),
]) {
    added.emit(unrelated);
    assert.equal(unrelated.opacity, 0.85);
}
assert.equal(calls.length, 0);
const editor = startupWindow('FL Studio');
added.emit(editor);
assert.equal(editor.opacity, 0);
assert.equal(calls[0][3], 'WaitForPaint');
calls[0].at(-1)(true);
assert.equal(editor.opacity, 0.85);
assert.equal(calls[1][3], 'Presented');
const welcome = startupWindow('Welcome to FL Studio - in trial mode');
added.emit(welcome);
assert.equal(welcome.opacity, 0);
assert.equal(timers[2].interval, 4500);
timers[2].timeout.emit();
assert.equal(welcome.opacity, 0.85);
calls[2].at(-1)(true);
assert.equal(calls.length, 4);
now += 45001;
const laterWelcome = startupWindow('Welcome to FL Studio');
added.emit(laterWelcome);
assert.equal(laterWelcome.opacity, 0.85);
timers[0].timeout.emit();
assert.deepEqual(calls.at(-1).slice(3), ['unloadScript', 'waydaw-fl-test']);

const nativeAdded = signal();
vm.runInNewContext(startupSource, {
    ...startupContext, workspace: { windowAdded: nativeAdded }, nativeStartup: true,
});
const nativeWelcome = startupWindow('Welcome to FL Studio');
nativeAdded.emit(nativeWelcome);
assert.equal(nativeWelcome.opacity, 0.85);
const nativeEditor = startupWindow('FL Studio 2026', { resourceClass: 'FL64.exe' });
nativeAdded.emit(nativeEditor);
assert.equal(nativeEditor.opacity, 0);
assert.equal(calls.at(-1)[3], 'WaitForPaint');
assert.equal(timers.at(-1).interval, 6800);
calls.at(-1).at(-1)(true);
assert.equal(nativeEditor.opacity, 0.85);
console.log('FL Studio startup scope, paint release and timeout checks passed.');
