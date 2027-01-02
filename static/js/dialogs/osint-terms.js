// The terms that have to be accepted before the first OSINT lookup.
import {api} from '../api.js';
import {attempt, button, h} from '../dom.js';
import {t} from '../i18n.js';
import {openDialog} from '../overlays.js';


export async function osintTerms(app) {
    const footer = h('footer', {class: 'dialog-foot'});
    const dialog = openDialog(t('Terms for OSINT lookups'), {footer});
    dialog.body.append(
        h('p', {}, t('Lookups of people, addresses and companies are only allowed for lawful, legitimate purposes:')),
        h('ul', {}, ['Respect privacy laws (GDPR, CCPA, local regulations).', 'No harassment, stalking or intimidation.',
            'No identity theft, fraud or unauthorized surveillance.', 'Keep to the rate limits and the terms of the sources.',
            'Lookups are logged for audit purposes.'].map(line => h('li', {}, t(line)))),
        h('p', {class: 'muted'}, t('Typical uses: security research, journalism, due diligence, academic work and authorized legal investigations.')));
    if (app.state.is_admin) {
        footer.append(button(t('Decline'), () => dialog.close(false)),
            button(t('Accept terms'), () => attempt(async () => {
                await api.post('/webui/osint-terms/accept');
                app.state.osint_accepted = true;
                dialog.close(true);
            }), {kind: 'primary'}));
    } else {
        dialog.body.append(h('p', {class: 'notice'}, t('An administrator has to accept these terms first.')));
        footer.append(button(t('Close'), () => dialog.close(false)));
    }
    return Boolean(await dialog.closed);
}
