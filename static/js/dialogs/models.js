// Choosing the model.
import {api} from '../api.js';
import {h, icon, toast} from '../dom.js';
import {formatNumber, t} from '../i18n.js';
import {FILTERS, labelBadges, modelLabels, modelSize} from '../model-labels.js';
import {openDialog} from '../overlays.js';
import {submitButton} from '../widgets.js';
import {busy, fill} from './common.js';

/** Is *name* the model in use? Ollama lists "qwen3" as "qwen3:latest". */
export function isCurrentModel(name, info) {
    const tagged = model => model.split('/').pop().includes(':') ? model : `${model}:latest`;
    return info.provider === 'ollama' ? tagged(name) === tagged(info.model) : name === info.model;
}

const providerLabel = name => ({ollama: 'Ollama', openai: 'OpenAI', anthropic: 'Anthropic', groq: 'Groq'}[name] ?? name);

/** Models of *provider* to choose from, always with the cloud model in use. */
function modelNames(provider, info) {
    if (provider.name === 'ollama') return info.installed;
    const inUse = provider.name === info.provider && info.model && !provider.suggestions.includes(info.model);
    return inUse ? [info.model, ...provider.suggestions] : provider.suggestions;
}

/**
 * A search field and the models of every provider, for the menu and, with *full*, the dialog.
 * Cloud providers without an API key start folded, and their models cannot be chosen.
 */
export function modelPicker(info, pick, {full = false} = {}) {
    const groups = info.providers.map(provider => {
        const local = provider.name === 'ollama';
        const active = provider.name === info.provider;
        const label = providerLabel(provider.name);
        const rows = modelNames(provider, info).map(name => {
            const current = active && isCurrentModel(name, info);
            const details = local ? info.details?.[name] : undefined;
            const labels = modelLabels(name, details, info.gpu_memory_gb);
            const node = h('button', {
                type: 'button', class: full ? 'model' : 'menu-item', role: full ? null : 'menuitem',
                'aria-current': current ? 'true' : null, disabled: !provider.ready || (full && current),
                onclick: () => pick(name, provider.name, current),
            }, h('span', {class: 'model-entry'}, h('span', {class: 'menu-text'}, name), labelBadges(labels, modelSize(details?.size))), current && icon('check'));
            return {node, labels, text: [label, name, ...labels.map(item => item.text())].join(' ').toLowerCase(), usable: provider.ready && !current};
        });
        const other = h('input', {type: 'text', required: true, placeholder: t('Other model name'), 'aria-label': t('Other model name'), spellcheck: 'false'});
        // Everything that is not a model: hidden while searching.
        const notes = [
            local && info.error && h('p', {class: 'notice error'}, t(info.error)),
            local && !info.error && !rows.length && h('p', {class: 'notice'}, t('No Ollama models installed. Run: ollama pull {model}', {model: provider.default_model})),
            full && provider.ready && !local && h('form', {class: 'inline-form', onsubmit: event => { event.preventDefault(); pick(other.value.trim(), provider.name); }},
                other, submitButton(t('Use'), {kind: ''})),
        ].filter(Boolean);
        const body = h('div', {class: 'model-list'},
            !provider.ready && h('p', {class: 'model-note'}, t('Needs {name} in the .env file on the server.', {name: provider.api_key_env})),
            rows.map(row => row.node), notes);
        const title = [h('span', {}, label), h('small', {}, !provider.ready ? t('No API key')
            : local ? t('Runs on your own hardware') : t('Cloud, requests leave this computer'))];
        let open = provider.ready;
        const fold = !provider.ready && h('button', {type: 'button', class: 'model-fold', onclick: () => { open = !open; show(open); }}, title, icon('chevron'));
        const show = shown => {
            body.hidden = !shown;
            if (fold) fold.setAttribute('aria-expanded', String(shown));
        };
        show(open);
        const node = h('section', {class: 'provider'}, h(full ? 'h3' : 'div', {class: 'provider-head'}, fold || title), body);
        return {node, rows, notes, filter(words, wanted) {
            let found = 0;
            for (const row of rows) {
                const hit = words.every(word => row.text.includes(word)) && (!wanted || row.labels.some(item => item.id === wanted));
                row.node.hidden = !hit;
                found += hit;
            }
            const filtering = words.length > 0 || Boolean(wanted);
            for (const note of notes) note.hidden = filtering;
            node.hidden = filtering && !found;
            show(filtering ? found > 0 : open);
            return found;
        }};
    });
    const nothing = h('p', {class: 'model-note', role: 'status'}, t('Nothing found'));
    nothing.hidden = true;
    let wanted = null; // the label chosen as a filter
    const update = () => {
        const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
        const found = groups.reduce((sum, group) => sum + group.filter(words, wanted), 0);
        nothing.hidden = found > 0 || !(words.length || wanted);
    };
    const used = FILTERS.filter(label => groups.some(group => group.rows.some(row => row.labels.includes(label))));
    const filters = used.map(label => h('button', {
        type: 'button', class: `model-label ${label.id}`, title: label.hint(), 'aria-pressed': 'false',
        onclick: () => {
            wanted = wanted === label.id ? null : label.id;
            used.forEach(({id}, index) => filters[index].setAttribute('aria-pressed', String(id === wanted)));
            update();
        },
    }, icon(label.icon), label.text()));
    const search = h('input', {
        type: 'search', class: 'model-search', placeholder: t('Search models'), 'aria-label': t('Search models'), spellcheck: 'false', autocomplete: 'off',
        oninput: update,
        onkeydown: event => {
            if (event.key !== 'Enter' || event.isComposing) return;
            event.preventDefault();
            if (search.value.trim()) groups.flatMap(group => group.rows).find(row => row.usable && !row.node.hidden)?.node.click();
        },
    });
    return h('div', {class: `model-picker ${full ? 'full' : ''}`.trim()}, search,
        filters.length > 1 && h('div', {class: 'model-filters', role: 'group', 'aria-label': t('Show only')}, filters), groups.map(group => group.node), nothing);
}

/** Below this, search results, pages and the chat hardly fit into one request. */
const SMALL_CONTEXT = 8192;

export async function switchModel(app, model, provider) {
    try {
        const {context_limit: limit} = await busy(t('Switching to {model}', {model}), () => api.post('/webui/model', {model, provider}));
        toast(t('Now using {model}', {model}));
        if (limit && limit < SMALL_CONTEXT) {
            toast(t('This model reads at most {n} tokens at once. Long pages and many sources do not fit.', {n: formatNumber(limit)}), 'error');
        }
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
        return modelPicker(info, (model, provider) => { dialog.close(); return switchModel(app, model, provider); }, {full: true});
    });
    return dialog.closed;
}
