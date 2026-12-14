// The Frontier fix key in the reviewer: on a copy whose collection has a
// deck "fix key test" holding an English Frontier card (tagged
// english-frontier, with no book attached, so no model is called), the
// add-on in its addons21 and "plugins": ["chinese_frontier"] in the
// settings, run `--test shell/harness/frontier-fix-key.js --test-page main`.
// Checks that "x" opens "Fix this sentence", that the panel starts in its
// first field, and that Enter in its notes box submits it with the note.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (what, fn, ms = 60000) => {
    const end = Date.now() + ms;
    for (;;) {
        const v = await fn();
        if (v) { return v; }
        if (Date.now() > end) { throw new Error("timed out waiting for " + what); }
        await sleep(100);
    }
};
const key = (k, code = "") => {
    document.activeElement?.blur?.();
    window.dispatchEvent(new KeyboardEvent("keydown", { key: k, code, bubbles: true, cancelable: true }));
};
const query = async (sql) => JSON.parse(JSON.stringify(await bridge("testQuery:" + sql)));
const panels = async () => (await bridge("testWindows")).filter((l) => l.startsWith("addon-panel-"));
// run `js` (an expression) in a window and get its JSON value back
const inWindow = async (label, js) => {
    await bridge(`testEval:${label}\npycmd("testStash:" + JSON.stringify((() => ${js})()))`);
    return until(`an answer from ${label}`, async () => {
        const v = await bridge("testStash");
        return v === null ? null : { v };
    }).then((r) => r.v);
};
const path = location.pathname;
log(`stage ${testStage}: ${path}`);

if (path === "/deck-browser" && testStage === 0) {
    const link = await until(
        "the test deck",
        () => [...document.querySelectorAll("button.deck-name")].find((e) => e.textContent.trim() === "fix key test"),
    );
    link.click();
    return { next: true };
}

if (path === "/deck-overview") {
    await until(
        "Study Now",
        () => [...document.querySelectorAll("button")].find((b) => /study now/i.test(b.textContent)),
    );
    key(" ", "Space");
    return { next: true };
}

if (path === "/_anki/legacyPageData") {
    const bottom = () => document.getElementById("_shellBottom").contentDocument;
    await until("a question", () => !!bottom()?.getElementById("ansbut"));
    const [[card]] = await query(
        "select c.id from cards c join notes n on c.nid = n.id where n.tags like '%english-frontier%'",
    );
    // the add-on's keys reach the page once the plugin host has answered
    await until("the fix key", () => (window.__shellKeys || []).includes("x"), 20000);
    key("x", "KeyX");
    const [panel] = await until("the fix panel", async () => (await panels()).length && panels(), 20000);
    await until("the form", () => inWindow(panel, "!!document.querySelector('textarea')"));
    const focused = await inWindow(
        panel,
        "document.hasFocus() + ' ' + document.activeElement.tagName + ' ' + (document.activeElement.placeholder || '')",
    );
    log(`panel ${panel}: focus ${focused}`);
    if (!/^(true|false) INPUT The repaired card/.test(focused)) {
        return { ok: false, error: "the first field isn't focused", focused };
    }
    // Enter closes the panel, so this sends no answer back
    await bridge(`testEval:${panel}
        const notes = document.querySelector("textarea");
        notes.focus();
        notes.value = "keyboard test";
        notes.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));`);
    await until("the panel to close", async () => !(await panels()).length, 20000);
    // the add-on kept the note's text (the seeded note isn't a parsed
    // passage, so it's handed over for editing rather than held)
    const kept = await until("the feedback recorded", async () => {
        const rows = await query("select cast(val as text) from config where key = 'englishFrontier'");
        return rows.length && rows[0][0].includes("keyboard test") && rows[0][0];
    }, 20000);
    return { ok: true, card, focused, kept };
}

return { ok: false, error: "unexpected page " + path };
