// Every CLI command as one action. The command palette, the slash menu in the
// text box and the help page are all drawn from this list.

/** Actions for the current caller. *app* performs them; see chat/commands.js. */
export function actions(app) {
    const {state} = app;
    const list = [
        {id: 'new', icon: 'edit', label: 'New chat', slash: ['new'], keys: 'Ctrl+Shift+O', run: app.newChat},
        {id: 'model', icon: 'chevron', label: 'Switch model', slash: ['model'], admin: true, run: app.modelDialog},
        {id: 'settings', icon: 'settings', label: 'Settings', slash: ['settings'], keys: 'Ctrl+,', run: () => app.settings()},
        {id: 'theme', icon: 'moon', label: 'Switch day and night mode', slash: ['theme'], run: app.toggleTheme},
        {id: 'memory', icon: 'memory', label: 'Memory', slash: ['memory', 'recall'], hint: 'View, add and delete entries', run: app.memory},
        {id: 'documents', icon: 'file', label: 'Local documents', slash: ['documents'], hint: 'Add, list and delete', admin: true, run: app.documents},
        {id: 'sources', icon: 'sources', label: 'Show or hide sources', slash: ['sources'], hint: 'Results of the latest search', chat: true, run: () => app.toggleSources()},
        {id: 'status', icon: 'status', label: 'Status and context usage', slash: ['status', 'stats'], run: app.status},
        {id: 'plugins', icon: 'plugin', label: 'Plugins', slash: ['plugins'], run: app.plugins},
        {id: 'help', icon: 'help', label: 'Help', slash: ['help', 'hilfe', '?'], run: app.help},
        {id: 'report-md', icon: 'download', label: 'Export last answer as Markdown', slash: ['export-report', 'export-report md'], chat: true, run: () => app.exportReport('md')},
        {id: 'report-txt', icon: 'download', label: 'Export last answer as text', slash: ['export-report txt'], chat: true, run: () => app.exportReport('txt')},
        {id: 'export-chat', icon: 'download', label: 'Export whole chat', slash: ['export-chat'], chat: true, run: app.exportChat},
        {id: 'export', icon: 'download', label: 'Export memory', slash: ['export', 'export-memory', 'speichere ab'], run: app.exportMemory},
        {id: 'clear', icon: 'trash', label: 'Clear this chat', slash: ['clear'], hint: 'Messages and context', chat: true, write: true, run: app.clearChat},
        {id: 'clear-cache', icon: 'trash', label: 'Clear cache', slash: ['clear-cache'], admin: true, run: app.clearCache},
        {id: 'clear-memory', icon: 'trash', label: 'Clear memory', slash: ['clear-memory', 'memory-clear'], write: true, run: app.clearMemory},
        {id: 'clear-all', icon: 'trash', label: 'Delete everything', slash: ['clear-all'], hint: 'All chats, cache and memory', admin: true, run: app.clearAll},
        {id: 'save', icon: 'check', label: 'Save chat', slash: ['save'], hint: 'Happens automatically', run: app.saveChat},
        {id: 'load', icon: 'retry', label: 'Reload chat', slash: ['load'], hint: 'Read it from disk again', chat: true, run: app.reloadChat},
        {id: 'unload', icon: 'server', label: 'Free model memory', slash: ['stop'], hint: 'Unloads the Ollama model from RAM and VRAM', admin: true, run: app.unloadModel},
        {id: 'restart', icon: 'restart', label: 'Restart agent', slash: ['restart'], hint: 'Loads config.json again', admin: true, run: app.restart},
        {id: 'sign-out', icon: 'close', label: 'Sign out', slash: ['exit', 'quit'], hint: 'Forgets the API key in this tab', run: app.signOut},
        ...(state.plugin_commands ?? []).map(name => ({
            id: `plugin-${name}`, icon: 'plugin', label: `/${name}`, hint: 'Plugin command', slash: [name], admin: true,
            run: args => app.pluginCommand(name, args),
        })),
    ];
    return list.filter(action => (!action.admin || state.is_admin) && (!action.write || state.can_write)
        && (!action.chat || app.hasMessages()));
}

/**
 * Resolve "/text" like the CLI does.
 * Returns {action, args}, {unknown, suggestion} for a single unknown word, or
 * null when it is an ordinary question that merely starts with a slash.
 */
export function parseCommand(text, available) {
    const input = text.replace(/^\/\s*/, '').trim();
    const lower = input.toLowerCase().replace(/\s+/g, ' ');
    const names = available.flatMap(action => action.slash.map(name => ({name, action})))
        .sort((a, b) => b.name.length - a.name.length);
    for (const {name, action} of names) {
        if (lower === name) return {action, args: ''};
        const takesArguments = action.id === 'model' || action.id === 'help' || action.id.startsWith('plugin-');
        if (takesArguments && lower.startsWith(`${name} `)) return {action, args: input.slice(name.length).trim()};
    }
    if (!/^[a-z][\w-]*$/i.test(input)) return null;
    const closest = names.map(({name}) => [distance(lower, name), name]).sort((a, b) => a[0] - b[0])[0];
    return {unknown: input, suggestion: closest && closest[0] <= Math.ceil(lower.length / 3) ? closest[1] : null};
}

function distance(a, b) {
    let row = Array.from({length: b.length + 1}, (_, index) => index);
    for (let i = 1; i <= a.length; i += 1) {
        const next = [i];
        for (let j = 1; j <= b.length; j += 1) {
            next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        }
        row = next;
    }
    return row[b.length];
}

/** Actions whose label or command contains every typed word, the closest matches first. */
export function search(list, text, translate = value => value) {
    const words = text.toLowerCase().split(/\s+/).filter(Boolean);
    const typed = words.join(' ');
    const rank = action => {
        if (action.slash.some(name => name.startsWith(typed))) return 0;
        return translate(action.label).toLowerCase().split(/\s+/).some(word => word.startsWith(words[0])) ? 1 : 2;
    };
    const found = list.filter(action => {
        const haystack = [translate(action.label), action.label, ...action.slash].join(' ').toLowerCase();
        return words.every(word => haystack.includes(word));
    });
    return words.length ? found.sort((a, b) => rank(a) - rank(b)) : found;
}
