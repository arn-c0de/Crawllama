// Building blocks of the dialogs.
import {append, h} from '../dom.js';
import {t} from '../i18n.js';
import {working} from '../llama.js';
import {openDialog} from '../overlays.js';


export const loading = () => h('p', {class: 'muted loading'}, working(), t('Loading…'));

const problem = error => h('p', {class: 'notice error'}, error.message);

/** Fill *target* with the result of an async render function. */
export async function fill(target, render) {
    target.replaceChildren(loading());
    try {
        target.replaceChildren(append(document.createDocumentFragment(), [await render()]));
    } catch (error) {
        target.replaceChildren(problem(error));
    }
}

/** Run a slow operation behind a blocking notice. */
export async function busy(message, operation) {
    const dialog = openDialog(message, {size: 'small', dismissible: false});
    dialog.body.append(h('p', {class: 'muted loading'}, working(),
        t('Running answers finish first. This can take a moment.')));
    try {
        return await operation();
    } finally {
        dialog.close();
        await dialog.closed;
    }
}
