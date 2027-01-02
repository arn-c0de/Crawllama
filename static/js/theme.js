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
})();
