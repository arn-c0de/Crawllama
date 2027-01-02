// Settings: appearance, config.json, data and version.
import {LANGUAGES} from '../../locales/index.js';
import {api} from '../api.js';
import {button, h, toast} from '../dom.js';
import {formatNumber, language, setLanguage, t} from '../i18n.js';
import {chosenMotion, MOTIONS, setMotion} from '../motion.js';
import {openDialog} from '../overlays.js';
import {facts, settingRow, submitButton} from '../widgets.js';
import {busy, loading} from './common.js';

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
    let shown = null; // key of the open tab

    const tabList = () => [
        {key: 'appearance', label: 'Appearance', render: () => appearance(app, dialog)},
        ...sections.map(section => ({key: section.key, label: section.label, render: () => form(section)})),
        {key: 'data', label: 'Data', render: () => dataPane(app, dialog)},
        {key: 'about', label: 'About', render: () => about(app)},
    ];

    function drawTabs() {
        const tabs = tabList();
        nav.replaceChildren(...tabs.map(item => h('button', {
            type: 'button', 'aria-current': item.key === shown ? 'page' : null, onclick: () => show(item.key),
        }, t(item.label))));
        nav.querySelector('[aria-current]')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
    }

    function show(key) {
        const tabs = tabList();
        const tab = tabs.find(candidate => candidate.key === key) ?? tabs[0];
        shown = tab.key;
        drawTabs();
        pane.replaceChildren(h('h3', {}, t(tab.label)), ...[tab.render()].flat());
        pane.scrollTop = 0;
    }

    function form(section) {
        const inputs = new Map();
        const save = submitButton(t('Save'), {disabled: true});
        const message = h('p', {class: 'notice error', hidden: true});
        const changed = () => Object.fromEntries(section.fields
            .map(field => [field.key, readField(field, inputs.get(field.key))])
            .filter(([, value], index) => value !== section.fields[index].value));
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

    if (app.state.is_admin && start !== 'appearance') pane.append(loading());
    else show(start);
    if (app.state.is_admin) {
        drawTabs();
        try {
            ({sections, editable} = await api.get('/webui/settings'));
        } catch (error) { toast(error.message, 'error'); }
        // A tab opened meanwhile stays, with what was entered in it.
        if (shown) drawTabs();
        else show(start);
    }
    return dialog.closed;
}

function segmented(name, options, value, onchange) {
    return h('div', {class: 'segmented', role: 'radiogroup', 'aria-label': name}, options.map(([key, label]) =>
        h('label', {}, h('input', {type: 'radio', name, value: key, checked: key === value, onchange: () => onchange(key)}),
            h('span', {}, label))));
}

function appearance(app, dialog) {
    return [
        settingRow(t('Theme'), segmented(t('Theme'), [['system', t('System')], ['light', t('Light')], ['dark', t('Dark')]],
            app.theme(), app.setTheme)),
        settingRow(t('Text size'), segmented(t('Text size'), [['small', t('Small')], ['normal', t('Normal')], ['large', t('Large')]],
            app.reading('size'), value => app.setReading('size', value))),
        settingRow(t('Width of the conversation'), segmented(t('Width of the conversation'), [['normal', t('Normal')], ['wide', t('Wide')]],
            app.reading('width'), value => app.setReading('width', value)), t('Wide leaves more room for tables')),
        settingRow(t('Language'), segmented(t('Language'), Object.entries(LANGUAGES).map(([code, entry]) => [code, entry.name]), language(), key => {
            setLanguage(key);
            app.redraw();
            dialog.close();
            settings(app);
        })),
        settingRow(t('Animations'), segmented(t('Animations'), MOTIONS.map(([key, label]) => [key, t(label)]), chosenMotion(), setMotion),
            t('Subtle shows only what reports progress. The setting of your system comes first.')),
        settingRow(t('Tips from the llama'), h('input', {type: 'checkbox', checked: app.tips(), 'aria-label': t('Tips from the llama'), onchange: event => app.setTips(event.target.checked)}),
            t('At most one a visit')),
    ];
}

function dataPane(app, dialog) {
    const {state} = app;
    const row = (label, hint, action, run, danger = true) => settingRow(t(label),
        button(t(action), async () => { if (await run() === true) dialog.close(); }, {kind: danger ? 'danger-outline' : ''}), t(hint));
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
    return [
        facts([[t('Version'), app.state.version], [t('Your role'), t(app.state.role)],
            [t('Model'), app.state.model || '–'], [t('Provider'), app.state.provider]]),
        h('p', {}, h('a', {href: '/docs', target: '_blank', rel: 'noopener'}, t('REST API documentation'))),
    ];
}
