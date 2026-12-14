// Copyright: Ankitects Pty Ltd and contributors
// License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

/** Requests for the latest value only, one at a time: `send(value, done)`
 * starts one, `done(result)` ends it, and `show` gets the result if no
 * newer value came meanwhile (else the newest is sent then). */
export function latestOnly<T, R>(
    send: (value: T, done: (result: R) => void) => void,
    show: (result: R) => void,
): (value: T) => void {
    let wanted: { value: T } | null = null;
    let pending = false;
    function start(): void {
        const asked = wanted!;
        pending = true;
        send(asked.value, (result) => {
            pending = false;
            if (wanted !== asked) {
                start();
            } else {
                show(result);
            }
        });
    }
    return (value: T) => {
        wanted = { value };
        if (!pending) {
            start();
        }
    };
}

/** The bridge's answer as sections: HTML strings only (Qt answers false). */
export function sectionsFrom(answer: unknown): string[] {
    return Array.isArray(answer) ? answer.filter((s): s is string => typeof s === "string") : [];
}
