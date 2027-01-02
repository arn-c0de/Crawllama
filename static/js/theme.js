// Runs before the first paint, so a dark page never flashes white.
(() => {
    let theme = null;
    try { theme = localStorage.getItem('crawllama_theme'); } catch { /* storage blocked */ }
    for (const [name, values] of [['size', ['small', 'large']], ['width', ['wide']]]) {
        let value = null;
        try { value = localStorage.getItem(`crawllama_${name}`); } catch { /* storage blocked */ }
        if (values.includes(value)) document.documentElement.dataset[name] = value;
    }
    if (theme === 'light' || theme === 'dark') document.documentElement.dataset.theme = theme;

    // The browser's own bar follows a chosen theme, not only the system's.
    const bars = [...document.querySelectorAll('meta[name="theme-color"]')].map(meta => [meta, meta.content]);
    const colourBar = () => {
        const chosen = {light: bars[0], dark: bars[1]}[document.documentElement.dataset.theme];
        for (const [meta, own] of bars) meta.content = chosen ? chosen[1] : own;
    };
    colourBar();
    new MutationObserver(colourBar).observe(document.documentElement, {attributeFilter: ['data-theme']});
})();
