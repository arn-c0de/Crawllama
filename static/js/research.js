// The CLI's search operators and special syntax as form fields: the person
// fills in a value, build() writes the query the agent understands.
import {t} from './i18n.js';



const quoted = value => /\s/.test(value) && !/^".*"$/.test(value) ? `"${value.replaceAll('"', '')}"` : value;

/** field: a second input in front of the text box; osint: needs the accepted terms;
    stays: remains chosen after sending, because follow-up questions mean the same source. */
export const RESEARCH = [
    {id: 'email', icon: 'mail', label: 'Email address', placeholder: 'name@example.com',
        hint: 'Domain, leaks and mentions', osint: true, build: text => `email:${quoted(text)}`},
    {id: 'phone', icon: 'phone', label: 'Phone number', placeholder: '+49 151 12345678',
        hint: 'Country, carrier and mentions', osint: true, build: text => `phone:${quoted(text)}`},
    {id: 'ip', icon: 'server', label: 'IP address', placeholder: '8.8.8.8',
        hint: 'Location, network and reputation', osint: true, build: text => `ip:${text}`},
    {id: 'domain', icon: 'globe', label: 'Domain', placeholder: 'example.com',
        hint: 'DNS, owner and technology', osint: true, build: text => `domain:${text}`},
    {id: 'username', icon: 'user', label: 'Username', placeholder: 'johndoe',
        hint: 'Profiles on social platforms', osint: true, build: text => `username:${quoted(text)}`},
    {id: 'company', icon: 'building', label: 'Company', placeholder: 'Example Ltd',
        hint: 'Website, management and risks', osint: true, build: text => `analyze company ${text}`},
    {id: 'site', icon: 'search', label: 'Search one website', placeholder: 'What should be found there?',
        hint: 'Only results from this domain', osint: true, field: 'github.com',
        build: (text, field) => `site:${field} ${text}`},
    {id: 'filetype', icon: 'file', label: 'Search a file type', placeholder: 'What should the file be about?',
        hint: 'PDF, DOCX, XLSX…', osint: true, field: 'pdf',
        build: (text, field) => `filetype:${field.replace(/^\./, '')} ${text}`},
    {id: 'inurl', icon: 'link', label: 'Word in the address', placeholder: 'What else should match?',
        hint: 'The URL contains this word', osint: true, field: 'admin', optionalText: true,
        build: (text, field) => `inurl:${field} ${text}`.trim()},
    {id: 'documents', icon: 'file', label: 'My documents', placeholder: 'What do you want to know from your documents?',
        hint: 'Answers only from the local documents', stays: true, build: text => t('{text} (in my documents)', {text})},
    {id: 'context', icon: 'chat', label: 'Only this chat', placeholder: 'Ask about what was said so far',
        hint: 'Answers without a new web search', build: text => `< ${text}`},
    {id: 'note', icon: 'note', label: 'Remember a note', placeholder: 'What should be remembered?',
        hint: 'Saved locally, never sent to the model', build: text => `remember note:${text}`},
];

export const researchTool = id => RESEARCH.find(tool => tool.id === id);

const OPERATOR = /^analyze company\b|(?:^|\s)(?:email|phone|ip|domain|username|site|inurl|intext|intitle|filetype|company-history|archive-coverage):\S/i;

/** Would this query run an OSINT lookup? */
export const needsTerms = text => OPERATOR.test(text) && !/^(?:remember|forget|recall)\b/i.test(text);
