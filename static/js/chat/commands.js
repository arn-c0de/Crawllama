// What the menus, the command palette and the slash commands can do.
import {errorText} from '../answers.js';
import {api, hasApiKey, setApiKey} from '../api.js';
import {busy} from '../dialogs/common.js';
import {documents} from '../dialogs/documents.js';
import {help} from '../dialogs/help.js';
import {clearMemory, exportMemory, forgetMemory, memory} from '../dialogs/memory.js';
import {modelDialog} from '../dialogs/models.js';
import {pluginCommand, plugins} from '../dialogs/plugins.js';
import {settings} from '../dialogs/settings.js';
import {status} from '../dialogs/status.js';
import {attempt, download, toast} from '../dom.js';
import {t} from '../i18n.js';
import {confirmDialog} from '../overlays.js';
import {finishLeaving, forgetLeaving, leaving, updateSummary} from './chats.js';
import {drawComposer, input} from './composer.js';
import {composerModel} from './model-menu.js';
import {openChat} from './navigation.js';
import {drawSidebar} from './sidebar.js';
import {drawSources, toggleSources} from './source-panel.js';
import {$, app} from './state.js';
import {drawThread} from './thread.js';
import {drawTopbar} from './topbar.js';


Object.assign(app, {
    refreshState: () => attempt(async () => {
        app.state = await api.get('/webui/state');
        drawTopbar();
        drawSidebar();
        // Only the button: redrawing the whole box could disturb typing.
        $('composer-model')?.replaceWith(composerModel());
    }),
    redraw() {
        drawSidebar();
        drawTopbar();
        drawComposer();
        drawThread();
    },

    settings: start => settings(app, start),
    modelDialog: wanted => modelDialog(app, wanted),
    memory: () => memory(app),
    status: () => status(app),
    plugins: () => plugins(app),
    documents: files => documents(app, Array.isArray(files) ? files : []),
    pluginCommand: (name, args) => pluginCommand(app, name, args),
    help: () => help(app),
    exportMemory,
    clearMemory,

    newChat() { location.hash = ''; openChat(null); },
    useTool(tool, field = '') {
        app.tool = tool;
        app.chosen = {of: null, numbers: []};
        drawComposer();
        drawSources();
        if (!field || !$('tool-field')) return;
        $('tool-field').value = field;
        input().focus();
    },
    toggleSources: () => toggleSources(),

    async exportReport(format, message = app.chat?.messages.findLast(item => item.role === 'assistant' && !item.error)) {
        if (!message) return toast(t('This chat has no answer to export yet'));
        await attempt(async () => {
            const report = await api.get(`/chats/${app.chat.id}/messages/${message.id}/report?format=${format}`);
            download(report.filename, report.content, format === 'md' ? 'text/markdown' : 'text/plain');
        });
    },
    exportChat() {
        const {title, messages} = app.chat;
        const parts = messages.map(message => message.role === 'user'
            ? `## ${t('You')}\n\n${message.content}`
            : `## CrawlLama\n\n${message.content || errorText(message.error)}`);
        const name = title.replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-+|-+$/g, '').slice(0, 60) || 'chat';
        download(`${name}.md`, `# ${title}\n\n${parts.join('\n\n')}\n`, 'text/markdown');
    },
    saveChat: () => toast(t('Chats are saved automatically')),
    async reloadChat() { if (app.chat?.id) await openChat(app.chat.id, {fresh: true}); },
    async clearChat() {
        const {id} = app.chat;
        if (!await confirmDialog(t('Clear this chat?'), t('All messages and the context of this chat are deleted.'), t('Clear chat'))) return;
        await attempt(async () => {
            const result = await api.post(`/chats/${id}/clear`);
            if (app.chat?.id === id) app.chat.messages = [];
            updateSummary(result.chat);
            drawThread();
            toast(result.memory_entries ? t('Chat and memory cleared') : t('Chat cleared'));
        });
    },
    async clearCache() {
        if (!await confirmDialog(t('Clear cache?'), t('Saved search results and answers are deleted. Chats stay.'), t('Clear cache'))) return false;
        return attempt(async () => {
            await api.post('/cache/clear');
            toast(t('Cache cleared'));
        });
    },
    async deleteAllChats() {
        if (!await confirmDialog(t('Delete all chats?'), t('This cannot be undone.'), t('Delete all chats'))) return false;
        return attempt(async () => {
            await api.delete('/chats');
            forgetLeaving();
            app.chats = [];
            app.newChat();
            toast(t('All chats deleted'));
        });
    },
    async clearAll() {
        if (!await confirmDialog(t('Delete everything?'), t('All your chats, the cache and your memory are deleted. This cannot be undone.'), t('Delete everything'))) return false;
        return attempt(async () => {
            await api.delete('/chats');
            forgetLeaving();
            app.chats = [];
            app.newChat();
            await api.post('/cache/clear');
            await forgetMemory('all');
            toast(t('Everything deleted'));
        });
    },
    async unloadModel() {
        await attempt(async () => {
            await api.post('/webui/model/unload');
            toast(t('Model unloaded. The next question loads it again.'));
        });
    },
    async restart() {
        await attempt(async () => {
            const result = await busy(t('Restarting the agent'), () => api.post('/webui/restart'));
            toast(result.failed_plugins.length
                ? t('Restarted, but these plugins failed: {names}', {names: result.failed_plugins.join(', ')}) : t('Agent restarted'));
        });
        await app.refreshState();
    },
    async signOut() {
        if (!hasApiKey() && !app.state.remembered) return toast(t('You are working without a key. Just close the tab.'));
        await finishLeaving();
        leaving.clear();
        // A cookie that stays would sign in again at once.
        if (app.state.remembered && !await attempt(() => api.delete('/webui/login'))) return;
        setApiKey('');
        location.reload();
    },
});
