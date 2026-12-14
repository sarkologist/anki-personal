<!--
Copyright: Ankitects Pty Ltd and contributors
License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

An add-on's section on the stats page (the shell's
`deck_stats_will_render_content`). Its HTML goes in a shadow root, so its
styles and the page's don't mix; it inherits the page's font and text
colour. Its <script> tags don't run, but inline handlers (onerror, onload)
do: the HTML is trusted, and add-ons must escape their data in it.
-->
<script lang="ts">
    import { pageTheme } from "$lib/sveltelib/theme";

    export let html: string;

    function shadowHtml(host: HTMLElement, html: string) {
        const root = host.attachShadow({ mode: "open" });
        root.innerHTML = html;
        return {
            update(html: string) {
                root.innerHTML = html;
            },
        };
    }
</script>

<div
    class="addon-section"
    class:light={!$pageTheme.isDark}
    class:dark={$pageTheme.isDark}
    use:shadowHtml={html}
></div>

<style lang="scss">
    @use "$lib/sass/elevation" as *;

    // as the graphs' TitledContainer
    .addon-section {
        width: 100%;
        background: var(--canvas-elevated);
        border: 1px solid var(--border-subtle);
        border-radius: var(--border-radius-medium, 10px);
        padding: 0.5rem 1.25rem 0.75rem;
        color: var(--fg);
        overflow-x: auto;
        page-break-inside: avoid;

        &.light {
            @include elevation(3);
        }
        &.dark {
            @include elevation(4);
        }
    }
</style>
