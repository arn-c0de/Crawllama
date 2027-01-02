// Start of the chat app: what concerns the whole page. The parts are in chat/, the dialogs in dialogs/.
import {api} from './api.js';
import {stop} from './chat/answering.js';
import {input, welcome} from './chat/composer.js';
import {markSynced, openChat, syncChats} from './chat/navigation.js';
import {closeDrawer} from './chat/sidebar.js';
import {closeSources, sourcesBeside} from './chat/source-panel.js';
import {$, app} from './chat/state.js';
import {fromEnd} from './chat/thread.js';
import {drawThemeButton, drawTopbar} from './chat/topbar.js';
import {signIn} from './dialogs/sign-in.js';
import {attempt, button, h, toast} from './dom.js';
import {t} from './i18n.js';
import {palette} from './palette.js';
import {storage} from './storage.js';
import './chat/commands.js';

addEventListener('keydown', event => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
    const key = event.key.toLowerCase();
    if (key === 'k') { event.preventDefault(); palette(app); }
    else if (document.querySelector('dialog[open]')) return;
    else if (key === ',') { event.preventDefault(); app.settings(); }
    else if (key === 'o' && event.shiftKey) { event.preventDefault(); app.newChat(); }
});

addEventListener('keydown', event => {
    if (event.key !== 'Escape' || document.querySelector('dialog[open], .menu')) return;
    closeDrawer();
    closeSources();
});

// Typing anywhere on the page writes into the message box.
addEventListener('keydown', event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing || event.key.length !== 1 || event.key === ' ') return;
    // After choosing sources the question can be typed at once.
    const choosing = sourcesBeside() && document.activeElement?.matches('#sources input[type="checkbox"]');
    if ((!choosing && ![document.body, $('thread')].includes(document.activeElement)) || document.querySelector('dialog[open], .menu')) return;
    input()?.focus();
});

// Before the handlers of menus and dialogs, which close themselves with the same key.
addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.isComposing || !app.runs.has(app.chat?.id)) return;
    if (!document.querySelector('dialog[open], .menu, #thread textarea, .drawer-open, .sources-drawer') && !input()?.value.startsWith('/')) stop();
}, {capture: true});

// Without these handlers the browser would leave the app and open a dropped file.
const carriesFiles = event => event.dataTransfer?.types.includes('Files');

function takeFiles(files) {
    if (!files.length || !app.state || document.querySelector('dialog[open]')) return;
    if (app.state.is_admin) app.documents(files);
    else toast(t('Only administrators can add documents'), 'error');
}

addEventListener('dragover', event => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    const welcomeFile = Boolean(app.state?.is_admin) && !document.querySelector('dialog[open]');
    document.body.classList.toggle('dropping', welcomeFile);
    welcome.drag(welcomeFile);
});

addEventListener('dragleave', event => {
    if (event.relatedTarget) return;
    document.body.classList.remove('dropping');
    welcome.drag(false);
});

addEventListener('drop', event => {
    document.body.classList.remove('dropping');
    welcome.drag(false);
    if (!carriesFiles(event) || event.defaultPrevented) return;
    event.preventDefault();
    const files = [...event.dataTransfer.files]; // empty once the event is over
    if (files.length && app.state?.is_admin && !document.querySelector('dialog[open]')) welcome.feed(event.clientX, event.clientY).then(() => takeFiles(files));
    else takeFiles(files);
});

addEventListener('paste', event => {
    const files = [...event.clipboardData?.files ?? []];
    // Office programs add a picture to copied text: the text is what is wanted.
    if (!files.length || event.clipboardData.types.includes('text/plain')) return;
    event.preventDefault();
    takeFiles(files);
});

app.themeChanged = drawThemeButton;
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', drawThemeButton);

addEventListener('focus', syncChats);

document.addEventListener('visibilitychange', () => {
    if (!document.hidden && app.unseen) {
        app.unseen = 0;
        drawTopbar();
    }
    syncChats();
});

const chatFromUrl = () => /^#\/c\/([0-9a-f]{32})$/.exec(location.hash)?.[1] ?? null;

addEventListener('hashchange', () => {
    const id = chatFromUrl();
    if ($('thread').classList.contains('opening') || id !== (app.chat?.id ?? null)) openChat(id);
});

$('scrim').addEventListener('click', () => { closeDrawer(); closeSources(); });

let scrollFrame = 0;

const watchScroll = () => { scrollFrame ||= requestAnimationFrame(updateJump); };

function updateJump() {
    scrollFrame = 0;
    const thread = $('thread');
    document.body.classList.toggle('scrolled-up', app.hasMessages() && fromEnd(thread) > 200);
}

$('thread').addEventListener('scroll', watchScroll, {passive: true});

new MutationObserver(watchScroll).observe($('thread'), {childList: true, subtree: true});

async function start() {
    if (storage.get('sidebar') === 'hidden') document.body.classList.add('sidebar-hidden');
    if (storage.get('sources') === 'hidden') document.body.classList.add('sources-hidden');
    const load = async () => { app.state = await api.get('/webui/state'); };
    try {
        await load();
    } catch (error) {
        if (error.status === 401) await signIn(load);
        else {
            $('thread').replaceChildren(h('div', {class: 'welcome'}, h('h1', {}, t('CrawlLama cannot be loaded')),
                h('p', {class: 'notice error'}, error.message), button(t('Try again'), () => location.reload(), {kind: 'primary'})));
            return;
        }
    }
    await attempt(async () => { app.chats = (await api.get('/chats')).chats; });
    markSynced();
    await openChat(chatFromUrl());
    if (!app.state.agent_ready) toast(t('The agent did not start. Check the model and the server log.'), 'error');
}

start();
