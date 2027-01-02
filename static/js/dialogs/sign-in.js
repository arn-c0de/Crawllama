// Asks for the API key.
import {api, setApiKey} from '../api.js';
import {attempt, h} from '../dom.js';
import {t} from '../i18n.js';
import {llama} from '../llama.js';
import {openDialog} from '../overlays.js';
import {submitButton} from '../widgets.js';

/** Ask for the API key until the server accepts it. */
export async function signIn(check) {
    const dialog = openDialog(t('Sign in to CrawlLama'), {size: 'small sign-in', dismissible: false});
    dialog.node.querySelector('.dialog-head').append(llama({size: 144}));
    const input = h('input', {
        type: 'password', name: 'password', autocomplete: 'current-password', required: true, spellcheck: 'false',
    });
    const stay = h('input', {type: 'checkbox'});
    const message = h('p', {class: 'notice error', hidden: true});
    const submit = submitButton(t('Sign in'));
    dialog.body.append(h('form', {
        class: 'stack',
        onsubmit: async event => {
            event.preventDefault();
            submit.disabled = true;
            setApiKey(input.value.trim());
            try {
                const result = await check();
                // The sign-in itself worked: a cookie that cannot be set is only reported.
                if (stay.checked) await attempt(() => api.post('/webui/login').then(check));
                dialog.close(result);
            } catch (error) {
                setApiKey('');
                message.textContent = error.status === 401 ? t('This key was not accepted') : error.message;
                message.hidden = false;
                submit.disabled = false;
                input.select();
            }
        },
    },
    // Lets password managers file the key under a name.
    h('input', {type: 'text', name: 'username', autocomplete: 'username', value: 'crawllama', class: 'offscreen', tabindex: '-1', 'aria-hidden': 'true'}),
    h('label', {class: 'field'}, h('span', {}, t('API key')), input,
        h('small', {}, t('The value of CRAWLLAMA_API_KEY on the server. It is kept only until this tab is closed or reloaded.'))),
    h('label', {class: 'check'}, stay, h('span', {}, t('Stay signed in for 30 days'), h('small', {}, t('Only on your own device. An encrypted cookie keeps the key.')))),
    message, h('div', {class: 'dialog-foot'}, submit)));
    input.focus();
    return dialog.closed;
}
