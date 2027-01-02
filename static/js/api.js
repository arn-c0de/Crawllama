// REST client: API key, CSRF token and readable errors.
import {t} from './i18n.js';


// Kept in memory only. Anything in localStorage is readable by every script
// of this origin and would outlive the session.
let apiKey = '';
let csrfToken = '';
let keyVersion = 0;
const MAX_EVENT_CHARS = 5 * 1024 * 1024;

export function setApiKey(key) {
    apiKey = key;
    csrfToken = '';
    keyVersion += 1;
}

export const hasApiKey = () => Boolean(apiKey);

export class ApiError extends Error {
    constructor(status, message) {
        super(message);
        this.status = status;
    }
}

function describeError(status, data) {
    const detail = data?.detail;
    if (status === 429) return t('Too many requests. Wait a moment and try again.');
    if (typeof detail === 'string') return t(detail);
    if (Array.isArray(detail) && detail[0]?.msg) return t(detail[0].msg.replace(/^Value error, /, ''));
    return t('Request failed (HTTP {status})', {status});
}

function checkKey(version) {
    if (version !== keyVersion) throw new ApiError(401, t('The API key changed'));
}

async function send(method, url, body, version) {
    checkKey(version);
    const target = new URL(url, window.location.href);
    if (target.origin !== window.location.origin || target.username || target.password) {
        throw new ApiError(400, t('Invalid API address'));
    }
    const headers = {};
    if (apiKey) headers['X-API-Key'] = apiKey;
    if (method !== 'GET' && csrfToken) headers['X-CSRF-Token'] = csrfToken;
    const file = body instanceof Uint8Array;
    if (body !== undefined) headers['Content-Type'] = file ? 'application/octet-stream' : 'application/json';
    let response;
    try {
        response = await fetch(target.href, {
            method, headers, body: body === undefined || file ? body : JSON.stringify(body),
            mode: 'same-origin', redirect: 'error',
            keepalive: method === 'DELETE', // a deletion also goes through while the page is being closed
        });
    } catch {
        throw new ApiError(0, t('The server cannot be reached'));
    }
    checkKey(version);
    return response;
}

async function refreshCsrf(version) {
    csrfToken = '';
    const response = await send('POST', '/csrf-token', undefined, version);
    const data = await response.json().catch(() => null);
    checkKey(version);
    if (!response.ok) throw new ApiError(response.status, describeError(response.status, data));
    if (typeof data?.csrf_token !== 'string' || !data.csrf_token) {
        throw new ApiError(403, t('The server did not authorize this change'));
    }
    csrfToken = data.csrf_token;
}

async function request(method, url, body, version) {
    const writes = method !== 'GET';
    if (writes && !csrfToken) await refreshCsrf(version);
    let response = await send(method, url, body, version);
    if (response.ok) return response;
    let data = await response.json().catch(() => null);
    // Tokens expire after an hour: fetch a new one and repeat once.
    if (writes && response.status === 403 && String(data?.detail).includes('CSRF token')) {
        checkKey(version);
        await refreshCsrf(version);
        response = await send(method, url, body, version);
        if (response.ok) return response;
        data = await response.json().catch(() => null);
    }
    checkKey(version);
    throw new ApiError(response.status, describeError(response.status, data));
}

async function json(method, url, body) {
    const version = keyVersion;
    const response = await request(method, url, body, version);
    const data = await response.json();
    checkKey(version);
    return data;
}

export const api = {
    /** Get a fresh token beforehand, for a change that can only be sent once. Another tab may have replaced ours. */
    prepare: () => refreshCsrf(keyVersion),
    get: url => json('GET', url),
    post: (url, body) => json('POST', url, body),
    put: (url, body) => json('PUT', url, body),
    patch: (url, body) => json('PATCH', url, body),
    delete: (url, body) => json('DELETE', url, body),
};

/** Call *onEvent* for each line of a newline-delimited JSON reply. */
export async function stream(method, url, body, onEvent) {
    const version = keyVersion;
    const response = await request(method, url, body, version);
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    try {
        for (;;) {
            const {done, value} = await reader.read().catch(() => {
                throw new ApiError(0, t('The connection to the server was lost'));
            });
            checkKey(version);
            buffer += decoder.decode(value, {stream: !done});
            const lines = buffer.split('\n');
            buffer = lines.pop();
            if (buffer.length > MAX_EVENT_CHARS || lines.some(line => line.length > MAX_EVENT_CHARS)) {
                throw new ApiError(502, t('The server sent an oversized chat event'));
            }
            for (const line of lines) {
                if (!line.trim()) continue;
                checkKey(version);
                onEvent(JSON.parse(line));
            }
            if (done) {
                if (buffer.trim()) throw new ApiError(502, t('The chat stream ended during an event'));
                return;
            }
        }
    } finally {
        await reader.cancel().catch(() => {});
        reader.releaseLock();
    }
}
