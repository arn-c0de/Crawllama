// Context of the chat and state of the system.
import {api} from '../api.js';
import {h} from '../dom.js';
import {formatNumber, t} from '../i18n.js';
import {openDialog} from '../overlays.js';
import {facts} from '../widgets.js';
import {fill} from './common.js';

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
                facts([
                    [t('Conversation'), t('{n} tokens', {n: formatNumber(usage.conversation_tokens)})],
                    [t('Search results'), t('{n} tokens', {n: formatNumber(usage.search_result_tokens)})],
                    [t('Turns the agent remembers'), t('{used} of {max}', {used: usage.turns, max: usage.max_turns})],
                ]),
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
            const known = [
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
                facts(known),
            ];
        }),
    ]);
    return dialog.closed;
}
