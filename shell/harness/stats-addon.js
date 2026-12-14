// Copyright: Ankitects Pty Ltd and contributors
// License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

// Add-on sections on the Stats window, through Frontier's word coverage:
// a Chinese deck shows HSK levels, a French deck CEFR levels and frequency
// bands, a parent of both shows both, another deck neither. Run with
// --test-page stats on a copy with "plugins": ["chinese_frontier"] and
// both languages' decks set, and `stats-addon.json` in the copy's base
// folder: {"chinese", "french", "parent", "other": deck names, "shots": a
// folder for a PNG of each case, light and dark}. The coverage comes from
// the add-on's first scan, so the script waits for it.

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(what, f, ms = 15000) {
    const end = Date.now() + ms;
    while (Date.now() < end) {
        const v = await f();
        if (v) {
            return v;
        }
        await sleep(100);
    }
    throw new Error(`timed out waiting for ${what}`);
}

const errors = [];
window.addEventListener("error", (e) => errors.push(String(e.message)));
window.addEventListener("unhandledrejection", (e) => errors.push(String(e.reason)));

const checks = [];
function check(name, actual, expected) {
    const ok = JSON.stringify(actual) === JSON.stringify(expected);
    checks.push({ name, ok, actual, expected });
    log(`${ok ? "pass" : "FAIL"} ${name}: ${JSON.stringify(actual)}`);
}

const config = JSON.parse(await bridge("testReadFile:stats-addon.json"));
const sections = () => [...document.querySelectorAll(".addon-section")].map((e) => e.shadowRoot.textContent);
const what = (texts) =>
    texts.map((t) =>
        t.includes("after its first scan")
            ? "unscanned"
            : ["HSK level", "CEFR level", "Top 1000"].filter((w) => t.includes(w)).join("+")
    );

// as typed in the search box; a trailing space makes a repeat a change
let typed = 0;
function search(text) {
    const input = document.getElementById("statisticsSearchText");
    input.focus();
    input.value = text + " ".repeat(typed++ % 2);
    input.dispatchEvent(new Event("input"));
    input.dispatchEvent(new Event("change"));
}

async function shot(name) {
    // once the graphs have reloaded for the search, which moves the sections
    await until("the graphs", () => !document.querySelector(".spin.loading"));
    await sleep(1000);
    // the sections are last on the page
    for (let i = 0; i < 2; i++) {
        window.scrollTo(0, document.documentElement.scrollHeight);
        await sleep(500);
    }
    const path = `${config.shots}/stats-${name}.png`;
    check(`snapshot ${name}`, await bridge(`testSnapshot:stats\n${path}`), true);
}

await until("the page", () => document.getElementById("statisticsSearchText"));

// until the add-on has scanned: a section without its note
const deck = (name) => `deck:"${name}"`;
await until(
    "the first scan",
    async () => {
        search(deck(config.chinese));
        await sleep(1500);
        log(`waiting for the first scan: ${JSON.stringify(what(sections()))}`);
        return what(sections()).join() === "HSK level";
    },
    300000,
);

const cases = [
    ["chinese", deck(config.chinese), ["HSK level"]],
    ["french", deck(config.french), ["CEFR level+Top 1000"]],
    ["parent", deck(config.parent), ["HSK level", "CEFR level+Top 1000"]],
    ["other", deck(config.other), []],
    ["collection", "", ["HSK level", "CEFR level+Top 1000"]],
];
for (const [name, text, expected] of cases) {
    search(text);
    let shown = [];
    try {
        await until(name, () => {
            shown = what(sections());
            return JSON.stringify(shown) === JSON.stringify(expected);
        });
    } catch {
        // reported below
    }
    check(name, shown, expected);
    await shot(name);
}

// dark: the page's colours, the same sections
check("dark", await bridge("testTheme:dark"), true);
search(deck(config.parent));
await sleep(1500);
check("dark sections", what(sections()), ["HSK level", "CEFR level+Top 1000"]);
const fill = getComputedStyle(
    document.querySelector(".addon-section").shadowRoot.querySelector("svg text"),
).fill;
check("dark text is light", fill, getComputedStyle(document.body).color);
await shot("parent-dark");

check("page errors", errors, []);
return { ok: checks.every((c) => c.ok), checks };
