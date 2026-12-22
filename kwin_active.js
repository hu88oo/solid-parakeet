function report(w) {
    if (!w) return;
    try {
        callDBus("org.tiger.VoiceKey", "/wk", "org.tiger.VoiceKey",
                 "ActiveWindow", String(w.resourceClass), String(w.caption || ""),
                 String(w.pid));
    } catch (e) {}
}
workspace.windowActivated.connect(report);
report(workspace.activeWindow);
