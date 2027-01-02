// Runs before the first paint, so a dark page never flashes white.
(() => {
    let theme = null;
    try { theme = localStorage.getItem('crawllama_theme'); } catch { /* storage blocked */ }
    if (theme === 'light' || theme === 'dark') document.documentElement.dataset.theme = theme;
})();
