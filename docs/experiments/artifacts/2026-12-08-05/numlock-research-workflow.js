export const meta = {
  name: 'numlock-wayland-fcitx5',
  description: 'Find why NumLock is off at Plasma Wayland login with fcitx5 as KWin input method, and verify the explanation',
  phases: [
    { title: 'Research', detail: 'independent source investigations (KWin, fcitx5, bug trackers)' },
    { title: 'Verify', detail: 'adversarial check of the leading explanation and fix' },
  ],
}

const CONTEXT = `Environment: Debian 13, KDE Plasma 6.3.6 Wayland, kwin_wayland 6.3.6 (Debian 4:6.3.6-1+deb13u1), fcitx5 5.1.12 (fcitx5-hangul 5.1.6) launched BY KWin as its input method via kwinrc [Wayland] InputMethod=/usr/share/applications/org.fcitx.Fcitx5.desktop (zwp_input_method_v1 path). ~/.config/kcminputrc has [Keyboard] NumLock=0 (STATE_ON). /etc/sddm.conf.d/kde_settings.conf has Numlock=on for the greeter. Symptom: after login to the Wayland session NumLock is OFF (the /sys/class/leds/*numlock brightness is 0). Under the previous X11 session NumLock was on. The InputMethod setting was newly added in this session (before, fcitx5 ran as a plain autostart process without KWin IM).
KWin v6.3.6 src/xkb.cpp Xkb::updateKeymap applies the kcminputrc NumLock setting only once (static s_startup) and afterwards preserves numLockIsOn; then calls inputmethod->forwardModifiers(InputMethod::Force).
You may fetch public source with curl (raw.githubusercontent.com / invent.kde.org) into /tmp/claude-1000/s/731318117990/scratchpad/numlock-<yourname>/ and read it. Do NOT change any system or user configuration, do not restart services, do not send key events. Read-only investigation of the running machine is fine (e.g. journalctl --user -b, reading config files, /sys leds).`

const FINDING = {
  type: 'object',
  properties: {
    explanation: { type: 'string', description: 'mechanism that leaves NumLock off, with code locations (file:line at the exact tag) quoted' },
    confidence: { type: 'string', enum: ['high', 'medium', 'low'] },
    evidence: { type: 'array', items: { type: 'string' } },
    proposed_fixes: { type: 'array', items: { type: 'object', properties: { fix: { type: 'string' }, side_effects: { type: 'string' }, needs_root: { type: 'boolean' } }, required: ['fix', 'side_effects', 'needs_root'] } },
    open_questions: { type: 'array', items: { type: 'string' } },
  },
  required: ['explanation', 'confidence', 'evidence', 'proposed_fixes', 'open_questions'],
}

phase('Research')
const angles = [
  { key: 'kwin', prompt: 'Investigate KWin v6.3.6 sources: src/xkb.cpp (updateKeymap, s_startup, numlock), src/inputmethod.cpp (keyboard grab, forwardModifiers, how modifiers from the input method virtual keyboard / zwp_input_method_v1 grab are applied back to KWin xkb state), src/keyboard_input.cpp, and the wayland virtual keyboard implementation. Determine whether modifiers sent by the IM (or its virtual keyboard) can overwrite the locked NumLock that KWin set at startup, or whether keymap reloads when the IM connects reset it.' },
  { key: 'fcitx5', prompt: 'Investigate fcitx5 5.1.12 sources (github fcitx/fcitx5 tag 5.1.12): src/frontend/waylandim (waylandimserver.cpp, waylandimserverv2.cpp, virtual keyboard usage), and how it tracks xkb state from the grab keymap/modifiers events and what modifiers mask it forwards with zwp_virtual_keyboard_v1.modifiers. Also check fcitx5 changelogs / later releases for fixes mentioning NumLock, num lock, locked modifiers, or KWin.' },
  { key: 'reports', prompt: 'Search public bug trackers and discussions (bugs.kde.org, github fcitx/fcitx5 issues, invent.kde.org kwin MRs, Arch forum/wiki) for reports that NumLock is off at login on Plasma Wayland when an input method (fcitx5 or ibus or maliit) is configured as the KWin virtual keyboard, and any accepted workarounds or fixed versions. Use WebSearch/web fetch as available. Report exact URLs and versions.' },
]
const results = await parallel(angles.map(a => () =>
  agent(`${CONTEXT}\n\nYour angle (${a.key}): ${a.prompt}\nReturn the mechanism you believe explains the symptom from your angle, with evidence and candidate fixes that a user could apply without patching KWin (prefer user-level config). Say clearly if your angle finds no mechanism.`,
    { label: `research:${a.key}`, phase: 'Research', schema: FINDING })))
const found = results.filter(Boolean)
log(`${found.length}/3 research angles returned`)

phase('Verify')
const summary = JSON.stringify(found, null, 2)
const VERDICT = {
  type: 'object',
  properties: {
    best_explanation: { type: 'string' },
    refuted_claims: { type: 'array', items: { type: 'string' } },
    recommended_fix: { type: 'string', description: 'concrete steps, user-level if possible' },
    fix_confidence: { type: 'string', enum: ['high', 'medium', 'low'] },
    how_to_verify_after_relogin: { type: 'string' },
  },
  required: ['best_explanation', 'refuted_claims', 'recommended_fix', 'fix_confidence', 'how_to_verify_after_relogin'],
}
const verdicts = await parallel([0, 1].map(i => () =>
  agent(`${CONTEXT}\n\nIndependent researchers produced these findings:\n${summary}\n\nYou are skeptic #${i + 1}. Re-check the cited code yourself (fetch the exact tags) and try to REFUTE each mechanism and each proposed fix. Keep only what survives. Then give the best surviving explanation and the safest fix. If nothing survives, say the cause is unconfirmed and propose a diagnostic experiment instead.`,
    { label: `verify:${i + 1}`, phase: 'Verify', schema: VERDICT })))
return { found, verdicts: verdicts.filter(Boolean) }