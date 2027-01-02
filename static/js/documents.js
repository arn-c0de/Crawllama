// Turn chosen files into text and send them to the index in parts.
import {api} from './api.js';
import {t} from './i18n.js';


export const PART_CHARS = 30_000;
const MAX_PARTS = 100;
// Preserve the character limit for UTF-8 input without first loading an
// arbitrarily large file. Leave room for a possible UTF-8 BOM.
const MAX_FILE_BYTES = 3 * PART_CHARS * MAX_PARTS + 3;
// Leave space in the API's 128 KiB body for the name and upload metadata.
const MAX_JSON_TEXT_BYTES = 120 * 1024;
// As much as the server converts.
const MAX_OFFICE_BYTES = 25 * 1024 * 1024;
const encoder = new TextEncoder();

/** Decode a text file, or explain why it cannot be used. */
export function decodeText(bytes) {
    const head = String.fromCharCode(...bytes.subarray(0, 4));
    if (head === '%PDF' || ['PK\x03\x04', 'PK\x05\x06', 'PK\x07\x08'].includes(head)
        || bytes.subarray(0, 8000).includes(0)) {
        throw new Error(t('Only text, PDF and Word files (.docx) can be added. Save other files as text first.'));
    }
    let text;
    try { text = new TextDecoder('utf-8', {fatal: true}).decode(bytes); }
    catch { text = new TextDecoder('windows-1252').decode(bytes); }
    if (!text.trim()) throw new Error(t('The file is empty'));
    return text;
}

/** Cut at a paragraph or line end where possible, and never inside a character. */
export function splitParts(text, size = PART_CHARS) {
    const parts = [];
    for (let start = 0; start < text.length;) {
        let end = Math.min(start + size, text.length);
        const fits = position => encoder.encode(JSON.stringify(text.slice(start, position))).length <= MAX_JSON_TEXT_BYTES;
        if (!fits(end)) {
            let low = start + 1;
            while (low < end) {
                const mid = Math.ceil((low + end) / 2);
                if (fits(mid)) low = mid;
                else end = mid - 1;
            }
        }
        if (end < text.length) {
            const half = start + size / 2;
            const cut = [text.lastIndexOf('\n\n', end - 2) + 2, text.lastIndexOf('\n', end - 1) + 1].find(position => position > half);
            if (cut) end = cut;
            else if (/[\uD800-\uDBFF]/.test(text[end - 1])) end -= 1;
        }
        parts.push(text.slice(start, end));
        start = end;
    }
    return parts;
}

const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

/** The server allows a limited number of requests per minute: wait instead of failing. */
async function patiently(request) {
    for (let attempt = 0; ; attempt += 1) {
        try { return await request(); }
        catch (error) {
            if (error.status !== 429 || attempt >= 14) throw error;
            await pause(5000);
        }
    }
}

/** PDF and Word files are converted by the server, everything else is read here. */
async function readText(bytes, office) {
    const packed = ['%PDF', 'PK\x03\x04'].includes(String.fromCharCode(...bytes.subarray(0, 4)));
    return office && packed ? (await patiently(() => api.post('/documents/text', bytes))).text : decodeText(bytes);
}

export async function addDocument(file, onProgress = () => {}) {
    const office = /\.(?:pdf|docx)$/i.test(file.name);
    if (office && file.size > MAX_OFFICE_BYTES) throw new Error(t('The file is larger than 25 MB.'));
    if (!office && file.size > MAX_FILE_BYTES) throw new Error(t('The file is too long. Split it into files of up to 3 MB.'));
    const name = file.name.slice(0, 200);
    const parts = splitParts(await readText(new Uint8Array(await file.arrayBuffer()), office));
    if (parts.length > MAX_PARTS) throw new Error(t('The file is too long. Split it into files of up to 3 MB.'));
    let upload = null;
    try {
        for (const [part, text] of parts.entries()) {
            onProgress(part / parts.length);
            ({upload} = await patiently(() => api.post('/documents', {name, text, part, parts: parts.length, upload})));
        }
    } catch (error) {
        // An earlier version of the document stays; only the unfinished upload goes.
        if (upload) await patiently(() => api.delete('/documents', {name, upload})).catch(() => {});
        throw error;
    }
}
