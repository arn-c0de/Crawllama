// Dialogs: sign-in, settings, model, memory, status, plugins and help.
import {actions} from './actions.js';
import {api, setApiKey} from './api.js';
import {addDocument} from './documents.js';
import {append, button, closeMenu, confirmDialog, download, h, icon, iconButton, openDialog, toast} from './dom.js';
import {formatNumber, language, setLanguage, t} from './i18n.js';
import {RESEARCH} from './research.js';

const CATEGORIES = [
    ['emails', 'email', 'Emails'], ['phones', 'phone', 'Phone numbers'], ['ips', 'ip', 'IP addresses'],
    ['usernames', 'username', 'Usernames'], ['domains', 'domain', 'Domains'], ['notes', 'note', 'Notes'],
];

const loading = () => h('p', {class: 'muted loading'}, h('span', {class: 'spinner'}), t('Loading…'));
const problem = error => h('p', {class: 'notice error'}, error.message);

/** Fill *target* with the result of an async render function. */
async function fill(target, render) {
    target.replaceChildren(loading());
    try {
        target.replaceChildren(...append(document.createDocumentFragment(), [await render()]).childNodes);
    } catch (error) {
        target.replaceChildren(problem(error));
    }
}

/** Run a slow operation behind a blocking notice. */
export async function busy(message, operation) {
    const dialog = openDialog(message, {size: 'small', dismissible: false});
    dialog.body.append(h('p', {class: 'muted loading'}, h('span', {class: 'spinner'}),
        t('Running answers finish first. This can take a moment.')));
    try {
        return await operation();
    } finally {
        dialog.close();
        await dialog.closed;
    }
}

// ---------- sign-in ----------

/** Ask for the API key until the server accepts it. */
export async function signIn(check, reason = '') {
    const dialog = openDialog(t('Sign in to CrawlLama'), {size: 'small', dismissible: false});
    const input = h('input', {
        type: 'password', name: 'password', autocomplete: 'current-password', required: true, spellcheck: 'false',
    });
    const message = h('p', {class: 'notice error', hidden: !reason}, reason);
    const submit = h('button', {type: 'submit', class: 'button primary'}, t('Sign in'));
    dialog.body.append(h('form', {
        class: 'stack',
        onsubmit: async event => {
            event.preventDefault();
            submit.disabled = true;
            setApiKey(input.value.trim());
            try {
                dialog.close(await check());
            } catch (error) {
                setApiKey('');
                message.textContent = error.status === 401 ? t('This key was not accepted') : error.message;
                message.hidden = false;
                submit.disabled = false;
                input.select();
            }
        },
    },
    // Lets password managers file the key under a name.
    h('input', {type: 'text', name: 'username', autocomplete: 'username', value: 'crawllama', class: 'offscreen', tabindex: '-1', 'aria-hidden': 'true'}),
    h('label', {class: 'field'}, h('span', {}, t('API key')), input,
        h('small', {}, t('The value of CRAWLLAMA_API_KEY on the server. It is kept only until this tab is closed or reloaded.'))),
    message, h('div', {class: 'dialog-foot'}, submit)));
    input.focus();
    return dialog.closed;
}

// ---------- OSINT terms ----------

export async function osintTerms(app) {
    const footer = h('footer', {class: 'dialog-foot'});
    const dialog = openDialog(t('Terms for OSINT lookups'), {footer});
    dialog.body.append(
        h('p', {}, t('Lookups of people, addresses and companies are only allowed for lawful, legitimate purposes:')),
        h('ul', {}, ['Respect privacy laws (GDPR, CCPA, local regulations).', 'No harassment, stalking or intimidation.',
            'No identity theft, fraud or unauthorized surveillance.', 'Keep to the rate limits and the terms of the sources.',
            'Lookups are logged for audit purposes.'].map(line => h('li', {}, t(line)))),
        h('p', {class: 'muted'}, t('Typical uses: security research, journalism, due diligence, academic work and authorized legal investigations.')));
    if (app.state.is_admin) {
        footer.append(button(t('Decline'), () => dialog.close(false)),
            button(t('Accept terms'), async () => {
                try {
                    await api.post('/webui/osint-terms/accept');
                    app.state.osint_accepted = true;
                    dialog.close(true);
                } catch (error) { toast(error.message, 'error'); }
            }, {kind: 'primary'}));
    } else {
        dialog.body.append(h('p', {class: 'notice'}, t('An administrator has to accept these terms first.')));
        footer.append(button(t('Close'), () => dialog.close(false)));
    }
    return Boolean(await dialog.closed);
}

// ---------- settings ----------

function fieldInput(field, id) {
    if (field.type === 'bool') return h('input', {type: 'checkbox', class: 'switch', id, checked: field.value});
    if (field.type === 'choice') {
        const choices = field.choices.includes(field.value) ? field.choices : [field.value, ...field.choices];
        return h('select', {id}, choices.map(choice =>
            h('option', {value: choice, selected: choice === field.value}, t(choice))));
    }
    if (field.type === 'switch') {
        return h('select', {id}, [['', 'Model default'], ['true', 'On'], ['false', 'Off']].map(([key, label]) =>
            h('option', {value: key, selected: key === String(field.value ?? '')}, t(label))));
    }
    if (field.type === 'text') return h('input', {type: 'text', id, value: field.value, spellcheck: 'false'});
    return h('input', {
        type: 'number', id, value: field.value, min: field.min, max: field.max, required: true,
        step: field.type === 'int' ? 1 : 'any',
    });
}

function readField(field, input) {
    if (field.type === 'bool') return input.checked;
    if (field.type === 'switch') return input.value ? input.value === 'true' : null;
    if (field.type === 'int' || field.type === 'float') return Number(input.value);
    return input.value;
}

export async function settings(app, start = 'appearance') {
    const dialog = openDialog(t('Settings'), {size: 'large'});
    const nav = h('nav', {class: 'tabs', 'aria-label': t('Settings')});
    const pane = h('div', {class: 'tab-pane'});
    dialog.body.classList.add('split');
    dialog.body.append(nav, pane);

    let sections = [];
    let editable = false;
    if (app.state.is_admin) {
        pane.append(loading());
        try {
            ({sections, editable} = await api.get('/webui/settings'));
        } catch (error) { toast(error.message, 'error'); }
    }

    const tabs = [
        {key: 'appearance', label: 'Appearance', render: () => appearance(app, dialog)},
        ...sections.map(section => ({key: section.key, label: section.label, render: () => form(section)})),
        {key: 'data', label: 'Data', render: () => dataPane(app, dialog)},
        {key: 'about', label: 'About', render: () => about(app)},
    ];

    function show(key) {
        const tab = tabs.find(candidate => candidate.key === key) ?? tabs[0];
        nav.replaceChildren(...tabs.map(item => h('button', {
            type: 'button', 'aria-current': item === tab ? 'page' : null, onclick: () => show(item.key),
        }, t(item.label))));
        nav.querySelector('[aria-current]').scrollIntoView({block: 'nearest', inline: 'nearest'});
        pane.replaceChildren(h('h3', {}, t(tab.label)), ...[tab.render()].flat());
        pane.scrollTop = 0;
    }

    function form(section) {
        const inputs = new Map();
        const save = h('button', {type: 'submit', class: 'button primary', disabled: true}, t('Save'));
        const message = h('p', {class: 'notice error', hidden: true});
        const changed = () => Object.fromEntries(section.fields
            .map(field => [field.key, readField(field, inputs.get(field.key))])
            .filter(([key, value]) => value !== section.fields.find(field => field.key === key).value));
        const rows = section.fields.map(field => {
            const id = `setting-${section.key}-${field.key}`;
            const input = fieldInput(field, id);
            input.disabled = !editable;
            inputs.set(field.key, input);
            const range = field.min !== undefined ? `${formatNumber(field.min)} – ${formatNumber(field.max)}` : '';
            return h('div', {class: 'setting'},
                h('label', {for: id}, t(field.label),
                    (field.hint || range) && h('small', {}, [field.hint && t(field.hint), range].filter(Boolean).join(' · '))),
                input);
        });
        return [h('form', {
            class: 'settings-form',
            oninput: () => { save.disabled = !Object.keys(changed()).length; },
            onsubmit: async event => {
                event.preventDefault();
                message.hidden = true;
                try {
                    const result = await busy(t('Applying settings'),
                        () => api.put('/webui/settings', {changes: {[section.key]: changed()}}));
                    sections = result.sections;
                    for (const tab of tabs) {
                        const fresh = sections.find(candidate => candidate.key === tab.key);
                        if (fresh) tab.render = () => form(fresh);
                    }
                    await app.refreshState();
                    show(section.key);
                    toast(t('Settings saved'));
                } catch (error) {
                    message.textContent = error.message;
                    message.hidden = false;
                }
            },
        }, rows, section.key === 'llm' && h('p', {class: 'muted'}, t('Cloud providers read their API key from the .env file on the server.'), ' ',
            h('button', {type: 'button', class: 'link-button', onclick: () => { dialog.close(); app.modelDialog(); }}, t('Choose from the installed models'))),
        message,
        h('div', {class: 'form-foot'},
            h('small', {class: 'muted'}, editable ? t('Saved to config.json. The agent restarts with the new values.')
                : t('This installation only allows changes on the server itself.')), save))];
    }

    show(start);
    return dialog.closed;
}

function segmented(name, options, value, onchange) {
    return h('div', {class: 'segmented', role: 'radiogroup', 'aria-label': name}, options.map(([key, label]) =>
        h('label', {}, h('input', {type: 'radio', name, value: key, checked: key === value, onchange: () => onchange(key)}),
            h('span', {}, label))));
}

function appearance(app, dialog) {
    const row = (label, control) => h('div', {class: 'setting'}, h('span', {}, label), control);
    return [
        row(t('Theme'), segmented(t('Theme'), [['system', t('System')], ['light', t('Light')], ['dark', t('Dark')]],
            app.theme(), app.setTheme)),
        row(t('Language'), segmented(t('Language'), [['en', 'English'], ['de', 'Deutsch']], language(), key => {
            setLanguage(key);
            app.redraw();
            dialog.close();
            settings(app);
        })),
    ];
}

function dataPane(app, dialog) {
    const {state} = app;
    const row = (label, hint, action, run, danger = true) => h('div', {class: 'setting'},
        h('span', {}, t(label), h('small', {}, t(hint))),
        button(t(action), async () => { if (await run() === true) dialog.close(); }, {kind: danger ? 'danger-outline' : ''}));
    return [
        row('Export memory', 'All saved entries as JSON and text', 'Export', app.exportMemory, false),
        state.is_admin && row('Cache', 'Saved search results and answers of all users', 'Clear cache', app.clearCache),
        state.can_write && row('Memory', 'Saved emails, numbers, domains and notes', 'Clear memory', app.clearMemory),
        state.can_write && row('Chats', 'All chats in the sidebar', 'Delete all chats', app.deleteAllChats),
        state.is_admin && row('Everything', 'All chats, cache and memory', 'Delete everything', app.clearAll),
        state.is_admin && row('Agent', 'Loads config.json again and restarts all plugins', 'Restart agent', app.restart, false),
    ].filter(Boolean);
}

function about(app) {
    const entry = (label, value) => [h('dt', {}, label), h('dd', {}, value)];
    return [
        h('dl', {class: 'facts'}, entry(t('Version'), app.state.version), entry(t('Your role'), t(app.state.role)),
            entry(t('Model'), app.state.model || '–'), entry(t('Provider'), app.state.provider)),
        h('p', {}, h('a', {href: '/docs', target: '_blank', rel: 'noopener'}, t('REST API documentation'))),
    ];
}

// ---------- model ----------

/** Is *name* the model in use? Ollama lists "qwen3" as "qwen3:latest". */
export function isCurrentModel(name, info) {
    const tagged = model => model.split('/').pop().includes(':') ? model : `${model}:latest`;
    return info.provider === 'ollama' ? tagged(name) === tagged(info.model) : name === info.model;
}

export async function switchModel(app, model, provider) {
    try {
        await busy(t('Switching to {model}', {model}), () => api.post('/webui/model', {model, provider}));
        toast(t('Now using {model}', {model}));
        return true;
    } catch (error) {
        toast(error.message, 'error');
        return false;
    } finally {
        await app.refreshState();
    }
}

export async function modelDialog(app, wanted = '') {
    if (wanted) return switchModel(app, wanted);
    const dialog = openDialog(t('Choose a model'));
    await fill(dialog.body, async () => {
        const info = await api.get('/webui/models');
        const choose = async (model, provider) => { dialog.close(); await switchModel(app, model, provider); };
        return info.providers.map(provider => {
            const local = provider.name === 'ollama';
            const active = provider.name === info.provider;
            const names = local ? info.installed : [...provider.suggestions];
            if (active && !local && !names.includes(info.model)) names.unshift(info.model);
            const other = h('input', {type: 'text', required: true, placeholder: t('Other model name'), 'aria-label': t('Other model name'), spellcheck: 'false'});
            return h('section', {class: 'provider'},
                h('h3', {}, {ollama: 'Ollama', openai: 'OpenAI', anthropic: 'Anthropic', groq: 'Groq'}[provider.name] ?? provider.name,
                    h('small', {}, local ? t('Runs on your own hardware') : t('Cloud, requests leave this computer'))),
                local && info.error && h('p', {class: 'notice error'}, t(info.error)),
                local && !info.error && !names.length && h('p', {class: 'notice'}, t('No Ollama models installed. Run: ollama pull {model}', {model: provider.default_model})),
                !provider.ready && h('p', {class: 'muted'}, t('Needs {name} in the .env file on the server.', {name: provider.api_key_env})),
                provider.ready && h('div', {class: 'model-list'}, names.map(name => {
                    const current = active && isCurrentModel(name, info);
                    return h('button', {type: 'button', class: 'model', 'aria-pressed': String(current), disabled: current, onclick: () => choose(name, provider.name)},
                        h('span', {}, name), current && icon('check'));
                })),
                provider.ready && !local && h('form', {class: 'inline-form', onsubmit: event => { event.preventDefault(); choose(other.value.trim(), provider.name); }},
                    other, h('button', {type: 'submit', class: 'button'}, t('Use'))));
        });
    });
    return dialog.closed;
}

// ---------- memory ----------

export async function exportMemory() {
    try {
        const {data} = await api.get('/memory');
        const stamp = new Date().toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '_');
        const text = CATEGORIES.map(([plural, , label]) => {
            const items = data[plural] ?? [];
            return [`${t(label)} (${items.length})`, ...items.map(item => `  • ${item.value ?? item.text}`)].join('\n');
        }).join('\n\n');
        download(`memory_export_${stamp}.json`, JSON.stringify(data, null, 2), 'application/json');
        download(`memory_export_${stamp}.txt`, `CrawlLama Memory Export\n\n${text}\n`);
        toast(t('Memory exported as JSON and text'));
    } catch (error) { toast(error.message, 'error'); }
}

/** Delete the entries of a *category*, or only *value*. The server reports a refusal in its reply. */
export async function forgetMemory(category, value) {
    const result = await api.delete('/memory/forget', {category, value});
    if (result.status !== 'success') throw new Error(t(result.message));
}

export async function clearMemory() {
    if (!await confirmDialog(t('Clear memory?'), t('All saved emails, numbers, domains and notes are deleted. This cannot be undone.'), t('Clear memory'))) return false;
    try {
        await forgetMemory('all');
        toast(t('Memory cleared'));
        return true;
    } catch (error) {
        toast(error.message, 'error');
        return false;
    }
}

export async function memory(app) {
    const dialog = openDialog(t('Memory'));
    const filter = h('input', {type: 'search', placeholder: t('Search memory'), 'aria-label': t('Search memory'), oninput: () => draw()});
    const category = h('select', {'aria-label': t('Kind')}, CATEGORIES.map(([, singular, label]) => h('option', {value: singular}, t(label))));
    const value = h('input', {type: 'text', required: true, maxlength: 5000, placeholder: t('New entry'), 'aria-label': t('New entry')});
    category.value = 'note';
    const list = h('div', {class: 'memory-list'});
    const add = h('button', {type: 'submit', class: 'button primary'}, t('Add'));
    const wait = app.runs.size > 0 && h('p', {class: 'muted'}, t('An answer is in progress. Memory opens when it is finished.'));
    let data = {};

    const load = () => fill(list, async () => { ({data} = await api.get('/memory')); if (wait) wait.remove(); return rows(); });
    const draw = () => list.replaceChildren(...rows());

    function rows() {
        const needle = filter.value.trim().toLowerCase();
        const sections = CATEGORIES.map(([plural, singular, label]) => {
            const items = (data[plural] ?? []).filter(item => String(item.value ?? item.text).toLowerCase().includes(needle));
            return items.length > 0 && h('section', {},
                h('h3', {}, t(label), h('small', {}, String(items.length)),
                    app.state.can_write && !needle && h('button', {type: 'button', class: 'text-button', onclick: () => forget(singular, null, t(label))}, t('Delete all'))),
                h('ul', {}, items.map(item => {
                    const entry = item.value ?? item.text;
                    return h('li', {}, h('span', {}, entry),
                        app.state.can_write && iconButton('trash', t('Delete {entry}', {entry}), () => forget(singular, entry)));
                })));
        }).filter(Boolean);
        return sections.length ? sections : [h('p', {class: 'muted empty'}, needle ? t('Nothing found') : t('Nothing saved yet. Entries you add here can be used in every chat.'))];
    }

    async function forget(singular, entry, label) {
        if (!entry && !await confirmDialog(t('Delete all entries?'), label, t('Delete all'))) return;
        try {
            await forgetMemory(singular, entry);
        } catch (error) { toast(error.message, 'error'); }
        await load();
    }

    dialog.body.append(
        app.state.can_write && h('form', {class: 'inline-form', onsubmit: async event => {
            event.preventDefault();
            // Saving can wait for an answer in progress: show it and accept the entry only once.
            add.disabled = true;
            add.textContent = t('Saving …');
            try {
                const result = await api.post('/memory/remember', {category: category.value, value: value.value.trim()});
                if (result.status !== 'success') throw new Error(t('Not saved: the entry already exists or could not be stored'));
                value.value = '';
                await load();
            } catch (error) { toast(error.message, 'error'); } finally {
                add.disabled = false;
                add.textContent = t('Add');
            }
        }}, category, value, add) || '',
        h('div', {class: 'toolbar'}, filter, button(t('Export'), exportMemory, {iconName: 'download'})),
        wait || '', list);
    await load();
    return dialog.closed;
}

// ---------- status ----------

const percent = value => `${formatNumber(Math.round(value * 10) / 10)} %`;

function meter(label, used, max, detail, [medium, high] = [50, 80]) {
    const share = max > 0 ? Math.min(100, used / max * 100) : 0;
    return h('div', {class: 'meter'},
        h('div', {}, h('span', {}, label), h('span', {class: 'muted'}, detail)),
        h('div', {class: `bar ${share >= high ? 'high' : share >= medium ? 'medium' : ''}`, role: 'meter', 'aria-label': label,
            'aria-valuenow': Math.round(share), 'aria-valuemin': 0, 'aria-valuemax': 100}, h('div', {style: `width:${share}%`})));
}

const BUSY = [80, 92]; // a computer in normal use is no reason to warn

function duration(seconds) {
    const minutes = Math.floor(seconds / 60);
    return minutes >= 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes} min`;
}

export async function status(app) {
    const dialog = openDialog(t('Status'));
    const context = h('section', {});
    const system = h('section', {});
    dialog.body.append(context, system);
    await Promise.all([
        fill(context, async () => {
            if (!app.chat?.id) return [h('h3', {}, t('This chat')), h('p', {class: 'muted'}, t('Open a chat to see how much context it uses.'))];
            const usage = await api.get(`/chats/${app.chat.id}/context`);
            const used = usage.conversation_tokens + usage.search_result_tokens;
            return [
                h('h3', {}, t('This chat')),
                meter(t('Context used'), used, usage.max_tokens, t('{used} of {max} tokens', {used: formatNumber(used), max: formatNumber(usage.max_tokens)})),
                h('dl', {class: 'facts'},
                    h('dt', {}, t('Conversation')), h('dd', {}, t('{n} tokens', {n: formatNumber(usage.conversation_tokens)})),
                    h('dt', {}, t('Search results')), h('dd', {}, t('{n} tokens', {n: formatNumber(usage.search_result_tokens)})),
                    h('dt', {}, t('Turns the agent remembers')), h('dd', {}, t('{used} of {max}', {used: usage.turns, max: usage.max_turns}))),
            ];
        }),
        fill(system, async () => {
            // The agent and the memory are locked while an answer is written: their numbers follow later.
            const later = (request, read) => {
                const node = h('span', {}, '…');
                request.then(data => { node.textContent = read(data) ?? '–'; }, () => { node.textContent = '–'; });
                return node;
            };
            const stats = api.get('/stats').then(({agent_stats: agent}) => agent);
            const entries = api.get('/memory/stats');
            const [{system: machine, uptime}, health] = await Promise.all([api.get('/webui/system'), api.get('/health')]);
            const facts = [
                [t('Model'), app.state.model], [t('Tools'), later(stats, agent => agent.tools_available)],
                [t('Cache'), later(stats, ({cache}) => cache && t('{n} files, {size} MB', {n: formatNumber(cache.total_files), size: formatNumber(cache.total_size_mb)}))],
                [t('Memory entries'), later(entries, ({summary}) => summary?.total_entries)],
                [t('Local documents'), later(stats, ({rag}) => rag && (rag.enabled ? t('On') : t('Off')))],
                [t('Running for'), duration(uptime)],
            ];
            const down = Object.entries(health.components).filter(([, value]) => value !== 'healthy').map(([name]) => name);
            return [
                h('h3', {}, t('System')),
                h('p', {class: down.length ? 'notice error' : 'notice ok'}, down.length ? t('Not available: {names}', {names: down.join(', ')}) : t('All components are running')),
                machine && meter(t('Processor'), machine.cpu_percent, 100, percent(machine.cpu_percent), BUSY),
                machine && meter(t('RAM'), machine.memory_percent, 100, `${formatNumber(Math.round(machine.memory_used_gb))} / ${formatNumber(Math.round(machine.memory_total_gb))} GB`, BUSY),
                machine && meter(t('Disk'), machine.disk_percent, 100, percent(machine.disk_percent), BUSY),
                h('dl', {class: 'facts'}, facts.map(([label, value]) => [h('dt', {}, label), h('dd', {}, value)])),
            ];
        }),
    ]);
    return dialog.closed;
}

// ---------- plugins ----------

export async function pluginCommand(app, name, args) {
    const input = h('input', {type: 'text', value: args ?? '', placeholder: t('Arguments, separated by spaces'), 'aria-label': t('Arguments')});
    const output = h('pre', {class: 'output', hidden: true});
    const dialog = openDialog(`/${name}`);
    const run = async () => {
        output.hidden = false;
        output.textContent = t('Running…');
        try {
            const result = await api.post('/webui/plugin-command', {name, arguments: input.value});
            output.textContent = result.output || t('Done, no output');
        } catch (error) { output.textContent = error.message; }
    };
    dialog.body.append(h('form', {class: 'inline-form', onsubmit: event => { event.preventDefault(); run(); }},
        input, h('button', {type: 'submit', class: 'button primary'}, t('Run'))), output);
    if (args) await run();
    return dialog.closed;
}

export async function documents(app, files = []) {
    const dialog = openDialog(t('Local documents'));
    const list = h('div');
    const progress = h('p', {class: 'muted loading', role: 'status', hidden: true});
    const picker = h('input', {type: 'file', multiple: true, class: 'offscreen', tabindex: '-1', 'aria-hidden': 'true',
        onchange: () => { add([...picker.files]); picker.value = ''; }});
    let adding = false;

    const load = () => fill(list, async () => {
        const {documents: entries} = await api.get('/documents');
        if (!entries.length) return h('p', {class: 'muted empty'}, t('No documents yet.'));
        return [h('div', {class: 'row spaced'}, button(t('Ask about the documents'), () => {
            dialog.close();
            app.useTool(RESEARCH.find(tool => tool.id === 'documents'));
        }, {iconName: 'chat'})), h('ul', {class: 'plugin-list'}, entries.map(entry => h('li', {},
            h('div', {}, h('strong', {}, entry.name), h('small', {}, [
                t('{n} characters', {n: formatNumber(entry.characters)}), t('Passages: {n}', {n: formatNumber(entry.passages)}),
                entry.added && new Date(entry.added).toLocaleDateString(language()),
            ].filter(Boolean).join(' · '))),
            iconButton('trash', t('Delete {entry}', {entry: entry.name}), async () => {
                if (!await confirmDialog(t('Delete document?'), entry.name, t('Delete'))) return;
                try { await api.delete('/documents', {name: entry.name}); } catch (error) { toast(error.message, 'error'); }
                await load();
            }))))];
    });

    async function add(files) {
        if (adding || !files.length) return;
        adding = true;
        progress.hidden = false;
        let added = 0;
        for (const file of files) {
            const show = part => progress.replaceChildren(h('span', {class: 'spinner'}),
                `${t('Adding {name}', {name: file.name})} ${formatNumber(Math.round(part * 100))} %`);
            show(0);
            try {
                await addDocument(file, show);
                added += 1;
            } catch (error) { toast(`${file.name}: ${error.message}`, 'error'); }
        }
        adding = false;
        progress.hidden = true;
        if (added) toast(t('Documents added: {n}', {n: added}));
        await load();
    }

    const drop = h('button', {
        type: 'button', class: 'drop-zone', onclick: () => picker.click(),
        ondragover: event => { event.preventDefault(); drop.classList.add('over'); },
        ondragleave: () => drop.classList.remove('over'),
        ondrop: event => { event.preventDefault(); drop.classList.remove('over'); add([...event.dataTransfer.files]); },
    }, icon('file'), h('span', {}, t('Choose text files or drop them here'),
        h('small', {}, t('They stay on this server. The same name replaces the earlier version.'))));
    dialog.body.append(
        h('p', {class: 'muted'}, t('Ask about them with + and "My documents", or mention "my documents" in a question. Everyone who uses this installation can do so.')),
        drop, picker, progress, list);
    if (files.length) await add(files); else await load();
    return dialog.closed;
}

export async function plugins(app) {
    const dialog = openDialog(t('Plugins'));
    const load = () => fill(dialog.body, async () => {
        const {available, loaded, plugins: info} = await api.get('/plugins');
        const act = (name, action) => async () => {
            try {
                const result = await api.post(`/plugins/${encodeURIComponent(name)}/${action}`);
                toast(t(result.message));
            } catch (error) { toast(error.message, 'error'); }
            await app.refreshState();
            await load();
        };
        const names = [...new Set([...available, ...loaded])];
        return [
            h('p', {class: 'muted'}, t('A plugin can only be loaded if config.json lists it with its checksum.')),
            !names.length && h('p', {class: 'empty muted'}, t('No plugins found')),
            h('ul', {class: 'plugin-list'}, names.map(name => {
                const active = loaded.includes(name);
                const details = info[name] ?? {};
                return h('li', {},
                    h('div', {}, h('strong', {}, name), h('small', {}, active
                        ? [details.version && `v${details.version}`, details.description].filter(Boolean).join(' · ') || t('Loaded') : t('Not loaded'))),
                    app.state.is_admin && h('div', {class: 'row'}, active
                        ? [button(t('Reload'), act(name, 'reload')), button(t('Unload'), act(name, 'unload'))]
                        : button(t('Load'), act(name, 'load'))));
            })),
            app.state.plugin_commands.length > 0 && [h('h3', {}, t('Commands')), h('div', {class: 'row'},
                app.state.plugin_commands.map(name => button(`/${name}`, () => pluginCommand(app, name))))],
        ];
    });
    await load();
    return dialog.closed;
}

// ---------- help ----------

export function help(app) {
    closeMenu();
    const dialog = openDialog(t('Help'), {size: 'wide'});
    const row = (name, text, run) => h('tr', {}, h('td', {}, run
        ? h('button', {type: 'button', class: 'link-button', onclick: () => { dialog.close(); run(); }}, name) : name), h('td', {}, text));
    dialog.body.append(
        h('p', {}, t('Everything is available from the menus. Ctrl+K opens a search over all actions and chats. Typing / in the message box shows the same commands as the command line.')),
        h('h3', {}, t('Answer modes')),
        h('table', {class: 'help-table'}, h('tbody', {},
            row(t('Automatic'), t('Rates the question and picks the matching effort. Tries harder when the first answer is uncertain.')),
            row(t('Quick'), t('One pass, for simple questions.')), row(t('Web search'), t('One pass with a web search.')),
            row(t('Thorough'), t('Several linked searches, for comparisons and complex questions.')),
            row(t('Without web'), t('Only the model and this chat. Nothing is searched.')))),
        h('h3', {}, t('Research')),
        h('p', {class: 'muted'}, t('Open with + next to the message box.')),
        h('table', {class: 'help-table'}, h('tbody', {}, RESEARCH.map(tool => row(t(tool.label), t(tool.hint), () => app.useTool(tool))))),
        h('h3', {}, t('Commands')),
        h('table', {class: 'help-table'}, h('tbody', {}, actions(app).map(action => row(t(action.label),
            [h('code', {}, `/${action.slash[0]}`), action.keys && h('kbd', {}, action.keys)], () => action.run())))),
        h('h3', {}, t('Keyboard')),
        h('table', {class: 'help-table'}, h('tbody', {}, [
            ['Enter', t('Send')], ['Shift+Enter', t('New line')], ['↑', t('Edit the last question (empty message box)')],
            ['Esc', t('Stop the answer')], ['Ctrl+K', t('Search actions and chats')],
        ].map(([key, text]) => row(h('kbd', {}, key), text)))),
        h('h3', {}, t('Sources')),
        h('p', {}, t('The panel on the right lists the results of a search. Select some of them to ask a question about these pages, to summarize them or to compare two. Typing "sources 1, 3: your question", "source 2" or "compare source 1 and 2" does the same.')));
    return dialog.closed;
}
