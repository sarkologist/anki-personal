// Space and Enter show the answer but never rate the card; only the answer
// keys do. Run with `--test shell/harness/space-no-grade.js --test-page main`.
// The shell adds a test deck and makes it current; this script runs again
// on each page the main window loads, and `testStage` counts them.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (what, fn, ms = 60000) => {
    const end = Date.now() + ms;
    for (;;) {
        const v = await fn();
        if (v) { return v; }
        if (Date.now() > end) { throw new Error("timed out waiting for " + what); }
        await sleep(50);
    }
};
const key = (k, code = "") => {
    document.activeElement?.blur?.();
    window.dispatchEvent(new KeyboardEvent("keydown", { key: k, code, bubbles: true, cancelable: true }));
};
const query = async (sql) => JSON.parse(JSON.stringify(await bridge("testQuery:" + sql)));
const revlogs = async () =>
    (await query(`select count() from revlog where cid in (select id from cards where did = ${testDeck})`))[0][0];
const path = location.pathname;
log(`stage ${testStage}: ${path}`);

if (path === "/deck-browser" && testStage === 0) {
    const link = await until(
        "the test deck",
        () =>
            [...document.querySelectorAll("button.deck-name")].find((e) =>
                e.textContent.trim().startsWith("shell test")
            ),
    );
    link.click();
    return { next: true };
}

if (path === "/deck-overview" && testStage === 1) {
    await until(
        "Study Now",
        () => [...document.querySelectorAll("button")].find((b) => /study now/i.test(b.textContent)),
    );
    key(" ", "Space");
    return { next: true };
}

if (path === "/_anki/legacyPageData") {
    const bottom = () => document.getElementById("_shellBottom").contentDocument;
    const onQuestion = () => !!bottom()?.getElementById("ansbut");
    const onAnswer = () => bottom()?.querySelectorAll("button[data-ease]").length === 4;
    await until("a question", () => onQuestion());
    const typeans = document.getElementById("typeans");
    if (typeans) {
        typeans.value = "x";
    }
    key(" ", "Space");
    await until("the answer", () => onAnswer());
    const before = await revlogs();
    // focus an answer button too: Space used to rate with the focused one
    bottom().querySelector("button[data-ease='1']")?.focus();
    key(" ", "Space");
    key("Enter", "Enter");
    await sleep(1500);
    const afterSpace = await revlogs();
    if (afterSpace !== before || !onAnswer()) {
        return { ok: false, error: "Space/Enter rated the card", before, afterSpace };
    }
    key("k");
    await until("k to rate the card", async () => (await revlogs()) === before + 1);
    return { ok: true, before, afterSpace };
}

return { ok: false, error: `unexpected page ${path} at stage ${testStage}` };
