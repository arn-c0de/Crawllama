// Help.
import {actions} from '../actions.js';
import {h} from '../dom.js';
import {t} from '../i18n.js';
import {openDialog} from '../overlays.js';
import {RESEARCH} from '../research.js';


export function help(app) {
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
