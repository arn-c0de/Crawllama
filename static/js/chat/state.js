// What the chat app knows. Every other module reads and changes this one object;
// commands.js adds what the menus and slash commands can do.
import {storage} from '../storage.js';

export const MODES = [
    ['auto', 'Automatic', 'Picks the effort by question'],
    ['low', 'Quick', 'One pass, for simple questions'],
    ['mid', 'Web search', 'One pass with a web search'],
    ['high', 'Thorough', 'Several linked searches'],
    ['offline', 'Without web', 'Only the model and this chat'],
];

export const MAX_LENGTH = 5000;
export const PAGE = 100;

export const $ = id => document.getElementById(id);

// Earlier versions stored the key and typed queries permanently.
for (const key of ['api_key', 'input_query', 'input_osint', 'input_memory', 'input_category']) storage.remove(key);

export const app = {
    state: {plugin_commands: []},
    chats: [],
    chat: null,          // the open chat with its messages, null for a new one
    runs: new Map(),     // chat id -> {steps, started, following}
    drafts: new Map(),
    opened: new Map(), // chat id -> chat with its messages, the last ones read
    positions: new Map(), // chat id -> {top, updated}, where reading stopped
    mode: MODES.some(([key]) => key === storage.get('mode')) ? storage.get('mode') : 'auto',
    tool: null,
    chosen: {of: null, numbers: []}, // results picked in the source panel, and the answer they belong to
    sourcesOf: null,     // an earlier answer whose sources are shown instead of the latest
    filter: '',
    unseen: 0, // answers finished while the tab was in the background
    shown: PAGE, // chats drawn in the sidebar
    found: new Map(), // chat id -> text around the match of a search

    hasMessages: () => Boolean(app.chat?.messages.length),
    tips: () => storage.get('tips') !== 'off',
    setTips: on => storage.set('tips', on ? 'on' : 'off'),

    theme: () => document.documentElement.dataset.theme ?? 'system',
    setTheme(theme) {
        if (theme === 'system') {
            delete document.documentElement.dataset.theme;
            storage.remove('theme');
        } else {
            document.documentElement.dataset.theme = theme;
            storage.set('theme', theme);
        }
        app.themeChanged?.();
    },
    isDark: () => app.theme() === 'dark' || (app.theme() === 'system' && matchMedia('(prefers-color-scheme: dark)').matches),
    toggleTheme: () => app.setTheme(app.isDark() ? 'light' : 'dark'),

    reading: name => document.documentElement.dataset[name] ?? 'normal',
    /** Text *size* (small, normal, large) or column *width* (normal, wide). theme.js restores both. */
    setReading(name, value) {
        if (value === 'normal') {
            delete document.documentElement.dataset[name];
            storage.remove(name);
        } else {
            document.documentElement.dataset[name] = value;
            storage.set(name, value);
        }
    },
};
