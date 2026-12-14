// Copyright: Ankitects Pty Ltd and contributors
// License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

import { expect, test } from "vitest";

import { latestOnly } from "./addon-sections";

test("one request at a time, then only the latest value", () => {
    const sent: string[] = [];
    const replies: ((result: string) => void)[] = [];
    const shown: string[] = [];
    const ask = latestOnly<string, string>(
        (value, done) => {
            sent.push(value);
            replies.push(done);
        },
        (result) => shown.push(result),
    );
    ask("a");
    ask("b");
    ask("c");
    expect(sent).toEqual(["a"]);
    replies[0]("for a");
    // a's answer is stale: c goes next, b never
    expect(shown).toEqual([]);
    expect(sent).toEqual(["a", "c"]);
    replies[1]("for c");
    expect(shown).toEqual(["for c"]);
});

test("asking for the same value again while one is out sends it once more", () => {
    const sent: string[] = [];
    const replies: ((result: string) => void)[] = [];
    const ask = latestOnly<string, string>((value, done) => {
        sent.push(value);
        replies.push(done);
    }, () => undefined);
    ask("a");
    ask("a");
    replies[0]("x");
    expect(sent).toEqual(["a", "a"]);
});
