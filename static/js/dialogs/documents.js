// Local documents that questions can be asked about.
import {api} from '../api.js';
import {addDocument} from '../documents.js';
import {attempt, button, h, icon, iconButton, toast} from '../dom.js';
import {formatNumber, language, t} from '../i18n.js';
import {working} from '../llama.js';
import {confirmDialog, openDialog} from '../overlays.js';
import {researchTool} from '../research.js';
import {fill} from './common.js';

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
            app.useTool(researchTool('documents'));
        }, {iconName: 'chat'})), h('ul', {class: 'plugin-list'}, entries.map(entry => h('li', {},
            h('div', {}, h('strong', {}, entry.name), h('small', {}, [
                t('{n} characters', {n: formatNumber(entry.characters)}), t('Passages: {n}', {n: formatNumber(entry.passages)}),
                entry.added && new Date(entry.added).toLocaleDateString(language()),
            ].filter(Boolean).join(' · '))),
            iconButton('trash', t('Delete {entry}', {entry: entry.name}), async () => {
                if (!await confirmDialog(t('Delete document?'), entry.name, t('Delete'))) return;
                await attempt(() => api.delete('/documents', {name: entry.name}));
                await load();
            }))))];
    });

    async function add(files) {
        if (adding || !files.length) return;
        adding = true;
        progress.hidden = false;
        let added = 0;
        for (const file of files) {
            const text = h('span', {});
            progress.replaceChildren(working(), text);
            const show = part => { text.textContent = `${t('Adding {name}', {name: file.name})} ${formatNumber(Math.round(part * 100))} %`; };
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
    }, icon('file'), h('span', {}, t('Choose files or drop them here'),
        h('small', {}, t('Text, PDF and Word (.docx). They stay on this server. The same name replaces the earlier version.'))));
    dialog.body.append(
        h('p', {class: 'muted'}, t('Ask about them with + and "My documents", or mention "my documents" in a question. Everyone who uses this installation can do so.')),
        drop, picker, progress, list);
    if (files.length) await add(files); else await load();
    return dialog.closed;
}
