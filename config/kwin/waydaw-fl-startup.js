// The launcher supplies the target PID, D-Bus endpoint and runtime script name.
// Hide synchronously when KWin manages the window. A mapped window can still paint.
const startupEnds = Date.now() + 45000;
const paintTimeout = nativeStartup ? 6800 : 4500;
const seen = new Set();
const path = "/Startup";
const iface = "org.waydaw.FLStartup";
const log = "waydaw-fl-startup:";

workspace.windowAdded.connect(function (window) {
    if (Date.now() >= startupEnds || !window.managed ||
        window.pid !== targetPid || String(window.resourceClass).toLowerCase() !== "fl64.exe") return;

    const title = window.caption;
    const role = /^FL Studio(?: 2026)?$/.test(title) ? "main" :
        !nativeStartup && /^Welcome to FL Studio(?:$| - )/.test(title) ? "welcome" : "";
    if (!role || seen.has(role)) return;
    seen.add(role);

    const originalOpacity = window.opacity;
    const timer = new QTimer();
    timer.singleShot = true;
    let finished = false;
    function reveal(reason) {
        if (finished) return;
        finished = true;
        timer.stop();
        if (window && !window.deleted) window.opacity = originalOpacity;
        console.info(log, targetPid, role, "restored", Date.now(), reason);
        callDBus(targetBus, path, iface, "Presented", role);
    }

    timer.timeout.connect(function () { reveal("deadline"); });
    timer.start(paintTimeout);
    window.opacity = 0;
    console.info(log, targetPid, role, "hidden", Date.now(), window.opacity);
    callDBus(targetBus, path, iface, "WaitForPaint", role, function (painted) {
        reveal(painted === true ? "paint" : "fallback");
    });
});

// If the launch observer disappears, the per-window timers still restore
// visibility. This timer removes the inert script after the last reveal deadline.
const expiry = new QTimer();
expiry.singleShot = true;
expiry.timeout.connect(function () {
    callDBus("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "unloadScript", scriptName);
});
expiry.start(45000 + paintTimeout + 1000);
