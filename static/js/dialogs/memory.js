// The saved entries every chat can use.
import {api} from '../api.js';
import {attempt, button, download, h, iconButton, toast} from '../dom.js';
import {t} from '../i18n.js';
import {confirmDialog, openDialog} from '../overlays.js';
import {submitButton, textButton} from '../widgets.js';
import {fill} from './common.js';

const CATEGORIES = [
    ['emails', 'email', 'Emails'], ['phones', 'phone', 'Phone numbers'], ['ips', 'ip', 'IP addresses'],
    ['usernames', 'username', 'Usernames'], ['domains', 'domain', 'Domains'], ['notes', 'note', 'Notes'],
];

export async function exportMemory() {
    await attempt(async () => {
        const {data} = await api.get('/memory');
        const stamp = new Date().toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '_');
        const text = CATEGORIES.map(([plural, , label]) => {
            const items = data[plural] ?? [];
            return [`${t(label)} (${items.length})`, ...items.map(item => `  • ${item.value ?? item.text}`)].join('\n');
        }).join('\n\n');
        download(`memory_export_${stamp}.json`, JSON.stringify(data, null, 2), 'application/json');
        download(`memory_export_${stamp}.txt`, `CrawlLama Memory Export\n\n${text}\n`);
        toast(t('Memory exported as JSON and text'));
    });
}

/** Delete the entries of a *category*, or only *value*. The server reports a refusal in its reply. */
export async function forgetMemory(category, value) {
    const result = await api.delete('/memory/forget', {category, value});
    if (result.status !== 'success') throw new Error(t(result.message));
}

export async function clearMemory() {
    if (!await confirmDialog(t('Clear memory?'), t('All saved emails, numbers, domains and notes are deleted. This cannot be undone.'), t('Clear memory'))) return false;
    return attempt(async () => {
        await forgetMemory('all');
        toast(t('Memory cleared'));
    });
}

export async function memory(app) {
    const dialog = openDialog(t('Memory'));
    const filter = h('input', {type: 'search', placeholder: t('Search memory'), 'aria-label': t('Search memory'), oninput: () => draw()});
    const category = h('select', {'aria-label': t('Kind')}, CATEGORIES.map(([, singular, label]) => h('option', {value: singular}, t(label))));
    const value = h('input', {type: 'text', required: true, maxlength: 5000, placeholder: t('New entry'), 'aria-label': t('New entry')});
    category.value = 'note';
    const list = h('div', {class: 'memory-list'});
    const add = submitButton(t('Add'));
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
                    app.state.can_write && !needle && textButton(t('Delete all'), () => forget(singular, null, t(label)))),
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
        await attempt(() => forgetMemory(singular, entry));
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
