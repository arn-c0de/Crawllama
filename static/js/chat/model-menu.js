// The button with the model in use and the menu to switch it.
import {api} from '../api.js';
import {loading} from '../dialogs/common.js';
import {modelPicker, switchModel} from '../dialogs/models.js';
import {h, icon, toast} from '../dom.js';
import {t} from '../i18n.js';
import {modelLabels} from '../model-labels.js';
import {closeMenu, showMenu} from '../overlays.js';
import {touchScreen} from '../widgets.js';
import {app} from './state.js';

/** The model in use, which opens the list of models. In the message box, or in the top bar for readers. */
export function modelButton(attributes = {}, options = {}) {
    const {state} = app;
    const node = h('button', {
        type: 'button', class: 'model-button', title: t('Switch model'), 'aria-haspopup': 'menu', disabled: !state.is_admin,
        onclick: () => modelMenu(node, options), ...attributes,
    }, state.model && icon(modelLabels(state.model)[0].icon), h('span', {}, state.model || t('No model')), state.is_admin && icon('chevron'));
    return node;
}

export const composerModel = () => modelButton({id: 'composer-model', class: 'model-button in-composer'}, {above: true});

let knownModels = null; // the last list, shown until the current one arrives

/** Search and choose from the models of all providers. */
async function modelMenu(anchor, options) {
    if (anchor.getAttribute('aria-expanded') === 'true') return closeMenu();
    const list = h('div', {});
    const fill = info => list.replaceChildren(...[modelPicker(info, (name, provider, current) => {
        closeMenu();
        if (!current) switchModel(app, name, provider);
    })].flat());
    const {provider, model} = app.state;
    const before = knownModels && {...knownModels, provider, model};
    if (before) fill(before);
    else list.append(loading());
    showMenu(anchor, [
        list,
        h('hr'),
        {label: t('All providers and models'), icon: 'globe', run: () => app.modelDialog()},
        {label: t('Model settings'), icon: 'settings', run: () => app.settings('llm')},
        provider === 'ollama' && {label: t('Free model memory'), icon: 'server', run: app.unloadModel},
    ], {...options, wide: true});
    try {
        knownModels = await api.get('/webui/models');
    } catch (error) {
        if (list.isConnected) closeMenu();
        return toast(error.message, 'error');
    }
    // An unchanged list stays as it is, with what was typed into its search field.
    if (!list.isConnected || JSON.stringify(before) === JSON.stringify(knownModels)) return;
    const typed = list.querySelector('.model-search')?.value ?? '';
    fill(knownModels);
    const field = list.querySelector('.model-search');
    if (!field) return;
    if (typed) {
        field.value = typed;
        field.dispatchEvent(new Event('input'));
    }
    if (!touchScreen()) field.focus({preventScroll: true});
}
