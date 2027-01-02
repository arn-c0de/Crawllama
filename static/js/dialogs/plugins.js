// Plugins and their commands.
import {api} from '../api.js';
import {attempt, button, h, toast} from '../dom.js';
import {t} from '../i18n.js';
import {openDialog} from '../overlays.js';
import {submitButton} from '../widgets.js';
import {fill} from './common.js';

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
        input, submitButton(t('Run'))), output);
    if (args) await run();
    return dialog.closed;
}

export async function plugins(app) {
    const dialog = openDialog(t('Plugins'));
    const load = () => fill(dialog.body, async () => {
        const {available, loaded, plugins: info} = await api.get('/plugins');
        const act = (name, action) => async () => {
            await attempt(async () => toast(t((await api.post(`/plugins/${encodeURIComponent(name)}/${action}`)).message)));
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
