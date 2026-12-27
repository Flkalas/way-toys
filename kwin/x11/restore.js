// KWin unloads the main script immediately on disable, lock or shutdown.
for (const window of workspace.windowList()) {
    if (String(window.internalId) === saved.id &&
            Math.abs(window.opacity - saved.original * 0.5) < 0.00001) {
        window.opacity = saved.original;
    }
}
