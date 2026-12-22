// Fear state persistence: ~/.config/fear-tracker/{fear.json,fear.txt}.
// Shared format with server/fearstate.py; keep the two in sync.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

Gio._promisify(Gio.File.prototype, 'load_contents_async', 'load_contents_finish');
Gio._promisify(Gio.File.prototype, 'replace_contents_bytes_async', 'replace_contents_finish');

export const DEFAULT_MAX = 12;
export const MAX_LIMIT = 30;
export const MAX_COUNTDOWNS = 3;
export const COUNTDOWN_LIMIT = 30;
export const NAME_LIMIT = 32;
export const SHORT_RESTS = 2; // short rests allowed per long rest
export const MONTHS = [
    'Praios', 'Rondra', 'Efferd', 'Travia', 'Boron', 'Hesinde', 'Firun',
    'Tsa', 'Phex', 'Peraine', 'Ingerimm', 'Rahja', 'Namenloser',
];

const COUNTDOWN_ID = /^[A-Za-z0-9_-]{1,16}$/;

const MONITOR_DEBOUNCE_MS = 100;

export function clamp(value, lo, hi) {
    return Math.min(hi, Math.max(lo, value));
}

export function pipText(fear, max) {
    return '●'.repeat(fear) + '○'.repeat(max - fear);
}

/**
 * Every month has 30 days, except the thirteenth (Namenloser) with 5.
 *
 * @param {number} month - 1 to 13
 */
export function daysInMonth(month) {
    return month === MONTHS.length ? 5 : 30;
}

/**
 * Return a valid {day, month} (both 1-based); anything unusable becomes 1.
 *
 * @param {*} raw - parsed JSON
 */
export function normalizeDate(raw) {
    const month = Number.isInteger(raw?.month) ? clamp(raw.month, 1, MONTHS.length) : 1;
    const day = Number.isInteger(raw?.day) ? clamp(raw.day, 1, daysInMonth(month)) : 1;
    return {day, month};
}

/**
 * Keep the valid countdowns (at most MAX_COUNTDOWNS), dropping bad entries.
 *
 * @param {*} raw - parsed JSON
 */
export function normalizeCountdowns(raw) {
    if (!Array.isArray(raw))
        return [];
    const result = [];
    const seen = new Set();
    for (const c of raw) {
        if (result.length === MAX_COUNTDOWNS)
            break;
        if (!c || typeof c !== 'object' || !Number.isInteger(c.start))
            continue;
        if (typeof c.id !== 'string' || !COUNTDOWN_ID.test(c.id) || seen.has(c.id))
            continue;
        const start = clamp(c.start, 1, COUNTDOWN_LIMIT);
        result.push({
            id: c.id,
            name: typeof c.name === 'string' ? c.name.trim().slice(0, NAME_LIMIT) : '',
            start,
            value: Number.isInteger(c.value) ? clamp(c.value, 0, start) : start,
            kind: c.kind === 'progress' ? 'progress' : 'consequence',
        });
        seen.add(c.id);
    }
    return result;
}

/**
 * Validate a parsed fear.json object. Returns {fear, max, updated, countdowns,
 * shortRests, longRestAt, date} with clamped values, or null if the object is unusable.
 * shortRests is how many short rests are left before a long rest is due;
 * longRestAt is the time (unix ms) of the last long rest, 0 if none was taken.
 *
 * @param {*} raw - parsed JSON
 */
export function normalize(raw) {
    if (!raw || typeof raw !== 'object' || !Number.isInteger(raw.fear))
        return null;
    const max = Number.isInteger(raw.max) ? clamp(raw.max, 1, MAX_LIMIT) : DEFAULT_MAX;
    return {
        fear: clamp(raw.fear, 0, max),
        max,
        updated: Number.isInteger(raw.updated) ? raw.updated : 0,
        countdowns: normalizeCountdowns(raw.countdowns),
        shortRests: Number.isInteger(raw.shortRests)
            ? clamp(raw.shortRests, 0, SHORT_RESTS) : SHORT_RESTS,
        longRestAt: Number.isInteger(raw.longRestAt) && raw.longRestAt > 0 ? raw.longRestAt : 0,
        date: normalizeDate(raw.date),
    };
}

export class FearStore {
    /**
     * @param {Function} onExternalChange - called with the normalized state
     *   when another process (e.g. scripts/set_fear.py) rewrites fear.json
     */
    constructor(onExternalChange) {
        this._onExternalChange = onExternalChange;
        this._dir = Gio.File.new_for_path(
            GLib.build_filenamev([GLib.get_user_config_dir(), 'fear-tracker']));
        this._jsonFile = this._dir.get_child('fear.json');
        this._txtFile = this._dir.get_child('fear.txt');
        this._tableFile = this._dir.get_child('table.json');
        this._encoder = new TextEncoder();

        this._pending = null;
        this._writing = false;
        this._lastWritten = null;
        this._debounceId = 0;
        this._destroyed = false;

        GLib.mkdir_with_parents(this._dir.get_path(), 0o755);

        this._monitor = this._jsonFile.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, null);
        this._monitorId = this._monitor.connect('changed', () => this._queueReload());
    }

    get path() {
        return this._dir.get_path();
    }

    /** @returns {Promise<object|null>} the normalized state on disk, or null */
    async load() {
        try {
            const [bytes] = await this._jsonFile.load_contents_async(null);
            return normalize(JSON.parse(new TextDecoder().decode(bytes)));
        } catch {
            return null;
        }
    }

    /**
     * Persist a new state. Writes are serialized and coalesced, so rapid
     * key presses never interleave and the last value always wins.
     *
     * @param {object} state - {fear, max, countdowns, shortRests, longRestAt, date}
     */
    save({fear, max, countdowns, shortRests, longRestAt, date}) {
        this._pending = {fear, max, updated: Date.now(), countdowns, shortRests, longRestAt, date};
        if (!this._writing)
            this._flush().catch(e => console.error(`fear-tracker: write failed: ${e.message}`));
    }

    /**
     * Mirror the table-view settings into table.json for the server.
     *
     * @param {boolean} enabled
     * @param {number} port
     */
    saveTableConfig(enabled, port) {
        this._writeAtomic(this._tableFile, `${JSON.stringify({enabled, port})}\n`)
            .catch(e => console.error(`fear-tracker: table.json write failed: ${e.message}`));
    }

    async _flush() {
        this._writing = true;
        try {
            while (this._pending) {
                const state = this._pending;
                this._pending = null;
                // eslint-disable-next-line no-await-in-loop
                await this._writeAtomic(this._jsonFile, `${JSON.stringify(state)}\n`);
                // eslint-disable-next-line no-await-in-loop
                await this._writeAtomic(this._txtFile, pipText(state.fear, state.max));
                this._lastWritten = state;
            }
        } finally {
            this._writing = false;
        }
    }

    // Write to a hidden temp file in the same directory, then rename(2) it
    // over the target, so readers see either the old or the new file.
    async _writeAtomic(file, text) {
        const tmp = this._dir.get_child(
            `.${file.get_basename()}.${GLib.uuid_string_random()}.tmp`);
        await tmp.replace_contents_bytes_async(
            new GLib.Bytes(this._encoder.encode(text)),
            null, false, Gio.FileCreateFlags.NONE, null);
        if (GLib.rename(tmp.get_path(), file.get_path()) !== 0) {
            try {
                tmp.delete(null);
            } catch {}
            throw new Error(`could not rename ${tmp.get_path()}`);
        }
    }

    _queueReload() {
        if (this._debounceId)
            GLib.source_remove(this._debounceId);
        this._debounceId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, MONITOR_DEBOUNCE_MS, () => {
            this._debounceId = 0;
            this._reload().catch(logError);
            return GLib.SOURCE_REMOVE;
        });
    }

    async _reload() {
        // Our own writes also trigger the monitor; ignore them.
        if (this._writing || this._pending)
            return;
        const state = await this.load();
        if (this._destroyed || !state || this._writing || this._pending)
            return;
        if (this._lastWritten && state.updated === this._lastWritten.updated)
            return;
        this._lastWritten = state;
        this._onExternalChange(state);
    }

    destroy() {
        this._destroyed = true;
        if (this._debounceId) {
            GLib.source_remove(this._debounceId);
            this._debounceId = 0;
        }
        this._monitor.disconnect(this._monitorId);
        this._monitor.cancel();
        this._monitor = null;
        this._onExternalChange = null;
    }
}
