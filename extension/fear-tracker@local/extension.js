import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {
    COUNTDOWN_LIMIT, FearStore, MAX_COUNTDOWNS, MONTHS, NAME_LIMIT, SHORT_RESTS, clamp,
    daysInMonth, normalizeDate, pipText,
} from './state.js';
import {tableUrl} from './table.js';

const FLASH_MS = 450;
const DEFAULT_COUNTDOWN_START = 6;

// A menu row that only hosts its own widgets: clicking it does nothing. It
// stays reactive because St styles non-reactive widgets as :insensitive,
// which dims all of their text.
function contentItem() {
    const item = new PopupMenu.PopupBaseMenuItem({activate: false, hover: false, can_focus: false});
    item.track_hover = false;
    return item;
}

const FearIndicator = GObject.registerClass(
class FearIndicator extends PanelMenu.Button {
    /**
     * @param {object} actions - {step(delta), shortRest(), longRest(), stepShortRests(delta),
     *   stepDay(delta), stepMonth(delta), openPrefs(), quit(),
     *   tableUrl() (null while the table view is off),
     *   addCountdown(name, start, kind), stepCountdown(id, delta), removeCountdown(id)}
     */
    _init(actions) {
        super._init(0.5, 'Fear Tracker');
        this._actions = actions;
        this._flashId = 0;
        this._rowsIdleId = 0;
        this._countdowns = [];
        this._countdownKey = null;
        this._countdownRows = new Map();
        this._addStart = DEFAULT_COUNTDOWN_START;

        this._label = new St.Label({
            text: 'Fear –',
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'fear-tracker-label',
        });
        this.add_child(this._label);

        this._buildMenu();
        this.connect('destroy', () => this._onIndicatorDestroy());
    }

    _buildMenu() {
        const header = contentItem();
        const headerRow = new St.BoxLayout({x_expand: true, style_class: 'fear-tracker-header'});
        const headerBox = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
        });
        this._title = new St.Label({style_class: 'fear-tracker-title'});
        this._pips = new St.Label({style_class: 'fear-tracker-pips'});
        headerBox.add_child(this._title);
        headerBox.add_child(this._pips);
        headerRow.add_child(headerBox);
        for (const [icon, name, delta] of [
            ['list-remove-symbolic', 'Decrease Fear', -1],
            ['list-add-symbolic', 'Increase Fear', 1],
        ]) {
            const button = this._makeButton({icon_name: icon}, name,
                () => this._actions.step(delta), 'fear-tracker-small');
            button.y_align = Clutter.ActorAlign.CENTER;
            headerRow.add_child(button);
        }
        header.add_child(headerRow);
        this.menu.addMenuItem(header);

        const rests = contentItem();
        const restBox = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            style_class: 'fear-tracker-rests',
        });
        const restButtons = new St.BoxLayout({x_expand: true, style_class: 'fear-tracker-controls'});
        this._shortRestButton = this._makeButton({label: 'Short Rest'},
            'Short rest: gain 1d4 Fear', () => this._actions.shortRest());
        restButtons.add_child(this._shortRestButton);
        restButtons.add_child(this._makeButton({label: 'Long Rest'},
            'Long rest: gain 1d4 + players Fear', () => this._actions.longRest()));
        restBox.add_child(restButtons);

        // Short rests left before a long rest is due; −/+ fix mistakes
        // without rolling Fear.
        const restRow = new St.BoxLayout({x_expand: true, style_class: 'fear-tracker-rest-row'});
        restRow.add_child(new St.Label({
            text: 'Short rests left',
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        }));
        this._restDots = new St.Label({
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'fear-tracker-rest-dots',
        });
        restRow.add_child(this._restDots);
        restRow.add_child(this._makeButton({icon_name: 'list-remove-symbolic'},
            'One short rest fewer', () => this._actions.stepShortRests(-1), 'fear-tracker-small'));
        restRow.add_child(this._makeButton({icon_name: 'list-add-symbolic'},
            'One short rest more', () => this._actions.stepShortRests(1), 'fear-tracker-small'));
        restBox.add_child(restRow);

        this._restResult = new St.Label({style_class: 'fear-tracker-note', visible: false});
        restBox.add_child(this._restResult);
        rests.add_child(restBox);
        this.menu.addMenuItem(rests);

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Date'));
        const date = contentItem();
        const dateBox = new St.BoxLayout({
            x_expand: true,
            x_align: Clutter.ActorAlign.CENTER,
            style_class: 'fear-tracker-date',
        });
        this._dayLabel = this._addDateColumn(dateBox, 'day', delta => this._actions.stepDay(delta));
        this._monthLabel = this._addDateColumn(dateBox, 'month', delta => this._actions.stepMonth(delta));
        date.add_child(dateBox);
        this.menu.addMenuItem(date);

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Countdowns'));
        this._countdownSection = new PopupMenu.PopupMenuSection();
        this.menu.addMenuItem(this._countdownSection);
        this._buildAddForm();

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        // Shows the address players open on their phone; clicking copies it.
        this._tableItem = this.menu.addAction('Table view', () => {
            if (this._tableUrl)
                St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, this._tableUrl);
        });
        this._tableItem.add_style_class_name('fear-tracker-table');
        this.refreshTableUrl();
        this.menu.connect('open-state-changed', (_menu, open) => {
            if (open)
                this.refreshTableUrl();
        });
        this.menu.addAction('Preferences', () => this._actions.openPrefs());
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this.menu.addAction('Quit Fear Tracker', () => this._actions.quit());
    }

    // One column of the date picker, like in a clock app: a button above and
    // below the value. Returns the value's label.
    _addDateColumn(box, unit, step) {
        const column = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: `fear-tracker-date-column ${unit}`,
        });
        const label = new St.Label({
            x_align: Clutter.ActorAlign.CENTER,
            style_class: 'fear-tracker-date-value',
        });
        column.add_child(this._makeButton({icon_name: 'go-up-symbolic'},
            `Next ${unit}`, () => step(1), 'fear-tracker-small'));
        column.add_child(label);
        column.add_child(this._makeButton({icon_name: 'go-down-symbolic'},
            `Previous ${unit}`, () => step(-1), 'fear-tracker-small'));
        box.add_child(column);
        return label;
    }

    refreshTableUrl() {
        this._tableUrl = this._actions.tableUrl();
        this._tableItem.visible = this._tableUrl !== null;
        if (this._tableUrl)
            this._tableItem.label.text = `Table view: ${this._tableUrl.replace(/^http:\/\/|\/$/g, '')}`;
    }

    _buildAddForm() {
        this._addItem = contentItem();
        const box = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            style_class: 'fear-tracker-add',
        });

        this._nameEntry = new St.Entry({
            hint_text: 'New countdown name',
            can_focus: true,
            x_expand: true,
            style_class: 'fear-tracker-entry',
        });
        this._nameEntry.clutter_text.set_max_length(NAME_LIMIT);
        this._nameEntry.clutter_text.connect('activate', () => this._submitCountdown());
        box.add_child(this._nameEntry);

        const row = new St.BoxLayout({x_expand: true, style_class: 'fear-tracker-add-row'});
        row.add_child(new St.Label({text: 'Start', y_align: Clutter.ActorAlign.CENTER}));
        this._startLabel = new St.Label({
            text: `${this._addStart}`,
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'fear-tracker-start',
        });
        row.add_child(this._makeButton({icon_name: 'list-remove-symbolic'}, 'Lower start value',
            () => this._changeStart(-1), 'fear-tracker-small'));
        row.add_child(this._startLabel);
        row.add_child(this._makeButton({icon_name: 'list-add-symbolic'}, 'Raise start value',
            () => this._changeStart(1), 'fear-tracker-small'));

        this._kindButton = new St.Button({
            style_class: 'button fear-tracker-kind',
            label: 'Consequence',
            toggle_mode: true,
            can_focus: true,
            x_expand: true,
            accessible_name: 'Countdown type',
        });
        this._kindButton.connect('notify::checked', () => {
            this._kindButton.label = this._kindButton.checked ? 'Progress' : 'Consequence';
        });
        row.add_child(this._kindButton);
        row.add_child(this._makeButton({label: 'Add'}, 'Add countdown',
            () => this._submitCountdown(), 'fear-tracker-small'));
        box.add_child(row);

        this._addItem.add_child(box);
        this.menu.addMenuItem(this._addItem);

        this._fullItem = new PopupMenu.PopupMenuItem(
            `${MAX_COUNTDOWNS} countdowns active; delete one to add another`,
            {reactive: false, can_focus: false});
        this._fullItem.add_style_class_name('fear-tracker-note');
        this.menu.addMenuItem(this._fullItem);
    }

    _changeStart(delta) {
        this._addStart = clamp(this._addStart + delta, 1, COUNTDOWN_LIMIT);
        this._startLabel.text = `${this._addStart}`;
    }

    _submitCountdown() {
        if (this._countdowns.length >= MAX_COUNTDOWNS)
            return;
        const kind = this._kindButton.checked ? 'progress' : 'consequence';
        this._actions.addCountdown(this._nameEntry.get_text().trim(), this._addStart, kind);
        this._nameEntry.set_text('');
    }

    _makeButton(content, accessibleName, onClick, extraClass = 'fear-tracker-button') {
        const button = new St.Button({
            style_class: `button ${extraClass}`,
            can_focus: true,
            x_expand: extraClass === 'fear-tracker-button',
            accessible_name: accessibleName,
        });
        if (content.icon_name)
            button.child = new St.Icon({icon_name: content.icon_name, icon_size: 16});
        else
            button.label = content.label;
        button.connect('clicked', onClick);
        return button;
    }

    update(fear, max, countdowns, shortRests, date) {
        this._label.text = `Fear ${fear}`;
        this._dayLabel.text = `${date.day}.`;
        this._monthLabel.text = MONTHS[date.month - 1];
        this._restDots.text = `${'●'.repeat(shortRests)}${'○'.repeat(SHORT_RESTS - shortRests)}`;
        // St styles a non-reactive button as :insensitive (dimmed).
        this._shortRestButton.reactive = shortRests > 0;
        this._title.text = `Fear ${fear} / ${max}`;
        this._pips.text = pipText(fear, max);
        this._updateCountdowns(countdowns);
    }

    showRestResult(text) {
        this._restResult.text = text;
        this._restResult.visible = true;
    }

    _updateCountdowns(countdowns) {
        this._countdowns = countdowns;
        const full = countdowns.length >= MAX_COUNTDOWNS;
        this._addItem.visible = !full;
        this._fullItem.visible = full;

        const key = countdowns.map(c => c.id).join();
        if (key === this._countdownKey) {
            this._refreshCountdownRows();
            return;
        }
        // Rebuild later: this may run inside the clicked handler of a row's
        // delete button, which must not be destroyed during its own signal.
        this._countdownKey = key;
        if (!this._rowsIdleId) {
            this._rowsIdleId = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                this._rowsIdleId = 0;
                this._rebuildCountdownRows();
                return GLib.SOURCE_REMOVE;
            });
        }
    }

    _rebuildCountdownRows() {
        this._countdownSection.removeAll();
        this._countdownRows.clear();
        if (this._countdowns.length === 0) {
            const empty = new PopupMenu.PopupMenuItem('No countdowns', {reactive: false, can_focus: false});
            empty.add_style_class_name('fear-tracker-note');
            this._countdownSection.addMenuItem(empty);
        }
        for (const {id} of this._countdowns) {
            const item = contentItem();
            const box = new St.BoxLayout({x_expand: true, style_class: 'fear-tracker-cd-row'});
            const name = new St.Label({
                x_expand: true,
                y_align: Clutter.ActorAlign.CENTER,
                style_class: 'fear-tracker-cd-name',
            });
            const value = new St.Label({
                y_align: Clutter.ActorAlign.CENTER,
                style_class: 'fear-tracker-cd-value',
            });
            box.add_child(name);
            box.add_child(value);
            box.add_child(this._makeButton({icon_name: 'list-remove-symbolic'}, 'Tick down',
                () => this._actions.stepCountdown(id, -1), 'fear-tracker-small'));
            box.add_child(this._makeButton({icon_name: 'list-add-symbolic'}, 'Tick up',
                () => this._actions.stepCountdown(id, 1), 'fear-tracker-small'));
            box.add_child(this._makeButton({icon_name: 'window-close-symbolic'}, 'Delete countdown',
                () => this._actions.removeCountdown(id), 'fear-tracker-small'));
            item.add_child(box);
            this._countdownSection.addMenuItem(item);
            this._countdownRows.set(id, {name, value});
        }
        this._refreshCountdownRows();
    }

    _refreshCountdownRows() {
        for (const c of this._countdowns) {
            const row = this._countdownRows.get(c.id);
            if (!row)
                continue;
            row.name.text = c.name || 'Countdown';
            row.value.text = `${c.value} / ${c.start}`;
            row.value.style_class = `fear-tracker-cd-value ${c.kind}${c.value === 0 ? ' triggered' : ''}`;
        }
    }

    flash() {
        this._label.add_style_class_name('fear-tracker-flash');
        if (this._flashId)
            GLib.source_remove(this._flashId);
        this._flashId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, FLASH_MS, () => {
            this._flashId = 0;
            this._label.remove_style_class_name('fear-tracker-flash');
            return GLib.SOURCE_REMOVE;
        });
    }

    _onIndicatorDestroy() {
        if (this._flashId) {
            GLib.source_remove(this._flashId);
            this._flashId = 0;
        }
        if (this._rowsIdleId) {
            GLib.source_remove(this._rowsIdleId);
            this._rowsIdleId = 0;
        }
        this._actions = null;
    }
});

const KEYBINDINGS = {
    'increment-fear': ext => ext._step(1, true),
    'decrement-fear': ext => ext._step(-1, true),
    'reset-fear': ext => ext._set(0, true),
};

export default class FearTrackerExtension extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._max = this._settings.get_int('max-fear');
        this._fear = 0;
        this._countdowns = [];
        this._shortRests = SHORT_RESTS;
        this._longRestAt = 0;
        this._date = normalizeDate(null);
        this._pickedDay = this._date.day;
        this._osdIcon = Gio.FileIcon.new(
            this.dir.get_child('icons').get_child('fear-symbolic.svg'));

        this._indicator = new FearIndicator({
            step: delta => this._step(delta, false),
            shortRest: () => this._rest(false),
            longRest: () => this._rest(true),
            stepShortRests: delta => this._stepShortRests(delta),
            stepDay: delta => this._stepDay(delta),
            stepMonth: delta => this._stepMonth(delta),
            openPrefs: () => this.openPreferences(),
            quit: () => this._quit(),
            tableUrl: () => (this._settings.get_boolean('table-view')
                ? tableUrl(this._settings.get_int('table-port')) : null),
            addCountdown: (name, start, kind) => this._addCountdown(name, start, kind),
            stepCountdown: (id, delta) => this._stepCountdown(id, delta),
            removeCountdown: id => this._removeCountdown(id),
        });
        this._updateIndicator();
        Main.panel.addToStatusArea(this.uuid, this._indicator);

        this._store = new FearStore(state => this._adopt(state));
        this._settingsChangedId = this._settings.connect('changed::max-fear', () => {
            const max = this._settings.get_int('max-fear');
            if (max !== this._max)
                this._apply(this._fear, max, false);
        });
        this._tableChangedIds = ['changed::table-view', 'changed::table-port'].map(signal =>
            this._settings.connect(signal, () => this._syncTable()));
        this._syncTable();

        for (const [name, handler] of Object.entries(KEYBINDINGS)) {
            Main.wm.addKeybinding(name, this._settings,
                Meta.KeyBindingFlags.IGNORE_AUTOREPEAT,
                Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW,
                () => handler(this));
        }

        this._loadInitial().catch(logError);
    }

    disable() {
        for (const name of Object.keys(KEYBINDINGS))
            Main.wm.removeKeybinding(name);

        if (this._quitId) {
            GLib.source_remove(this._quitId);
            this._quitId = 0;
        }
        this._settings.disconnect(this._settingsChangedId);
        this._tableChangedIds.forEach(id => this._settings.disconnect(id));
        this._store.destroy();
        this._indicator.destroy();

        this._settings = null;
        this._store = null;
        this._indicator = null;
        this._osdIcon = null;
    }

    _syncTable() {
        this._store.saveTableConfig(this._settings.get_boolean('table-view'),
            this._settings.get_int('table-port'));
        this._indicator.refreshTableUrl();
    }

    // Quit: stop the overlay server (if it runs as the systemd user service) and
    // switch this extension off. The state is kept. To start again:
    //   gnome-extensions enable fear-tracker@local && systemctl --user start fear-overlay
    _quit() {
        try {
            Gio.Subprocess.new(['systemctl', '--user', 'stop', 'fear-overlay.service'],
                Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE);
        } catch (e) {
            console.warn(`fear-tracker: could not stop the overlay server: ${e.message}`);
        }
        // Disable from an idle callback: disable() destroys the menu whose
        // item is still handling this click.
        if (!this._quitId) {
            this._quitId = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                this._quitId = 0;
                Main.extensionManager.disableExtension(this.uuid);
                return GLib.SOURCE_REMOVE;
            });
        }
    }

    async _loadInitial() {
        const store = this._store;
        const state = await store.load();
        // The extension may have been disabled while we were reading.
        if (store !== this._store)
            return;
        if (state)
            this._adopt(state);
        else
            this._apply(this._fear, this._max, false);
    }

    // State written by someone else (or the persisted state at startup):
    // take it over, including max, without writing it back.
    _adopt({fear, max, countdowns, shortRests, longRestAt, date}) {
        this._max = max;
        this._fear = clamp(fear, 0, max);
        this._countdowns = countdowns;
        this._shortRests = shortRests;
        this._longRestAt = longRestAt;
        this._date = date;
        this._pickedDay = date.day;
        if (this._settings.get_int('max-fear') !== max)
            this._settings.set_int('max-fear', max);
        this._updateIndicator();
    }

    _updateIndicator() {
        this._indicator.update(this._fear, this._max, this._countdowns, this._shortRests,
            this._date);
    }

    _step(delta, fromShortcut) {
        this._set(this._fear + delta, fromShortcut);
    }

    _set(value, fromShortcut) {
        this._apply(value, this._max, fromShortcut);
    }

    // Daggerheart: the GM gains 1d4 Fear on a short rest and 1d4 + the
    // number of players on a long rest. The party gets SHORT_RESTS short
    // rests per long rest; a long rest refills them.
    _rest(long) {
        if (!long && this._shortRests === 0) {
            this._indicator.showRestResult('No short rests left: take a long rest first');
            return;
        }
        if (long) {
            this._shortRests = SHORT_RESTS;
            this._longRestAt = Date.now();
        } else {
            this._shortRests--;
        }

        const roll = GLib.random_int_range(1, 5);
        const players = long ? this._settings.get_int('player-count') : 0;
        const before = this._fear;
        this._set(before + roll + players, false);

        const gained = this._fear - before;
        const dice = long ? `1d4 (${roll}) + ${players} players` : `1d4 (${roll})`;
        const capped = gained < roll + players ? ', capped at max' : '';
        this._indicator.showRestResult(
            `${long ? 'Long' : 'Short'} rest: ${dice} → +${gained} Fear${capped}`);
    }

    _stepShortRests(delta) {
        this._shortRests = clamp(this._shortRests + delta, 0, SHORT_RESTS);
        this._apply(this._fear, this._max, false);
    }

    // One day on or back; past either end of a month the month turns too.
    _stepDay(delta) {
        let {day, month} = this._date;
        day += delta;
        if (day > daysInMonth(month)) {
            month = month % MONTHS.length + 1;
            day = 1;
        } else if (day < 1) {
            month = month === 1 ? MONTHS.length : month - 1;
            day = daysInMonth(month);
        }
        this._pickedDay = day;
        this._date = {day, month};
        this._apply(this._fear, this._max, false);
    }

    _stepMonth(delta) {
        const month = (this._date.month - 1 + delta + MONTHS.length) % MONTHS.length + 1;
        // Namenloser is short: go back to the picked day once the month has it again.
        this._date = {day: Math.min(this._pickedDay, daysInMonth(month)), month};
        this._apply(this._fear, this._max, false);
    }

    _addCountdown(name, start, kind) {
        if (this._countdowns.length >= MAX_COUNTDOWNS)
            return;
        start = clamp(start, 1, COUNTDOWN_LIMIT);
        const id = GLib.uuid_string_random().slice(0, 8);
        this._countdowns = [...this._countdowns,
            {id, name: name.slice(0, NAME_LIMIT), start, value: start, kind}];
        this._apply(this._fear, this._max, false);
    }

    _stepCountdown(id, delta) {
        this._countdowns = this._countdowns.map(c =>
            c.id === id ? {...c, value: clamp(c.value + delta, 0, c.start)} : c);
        this._apply(this._fear, this._max, false);
    }

    _removeCountdown(id) {
        this._countdowns = this._countdowns.filter(c => c.id !== id);
        this._apply(this._fear, this._max, false);
    }

    _apply(fear, max, fromShortcut) {
        this._max = max;
        this._fear = clamp(fear, 0, max);
        this._updateIndicator();
        this._store.save({
            fear: this._fear,
            max: this._max,
            countdowns: this._countdowns,
            shortRests: this._shortRests,
            longRestAt: this._longRestAt,
            date: this._date,
        });

        if (fromShortcut) {
            this._indicator.flash();
            if (this._settings.get_boolean('show-osd')) {
                Main.osdWindowManager.showAll(this._osdIcon,
                    `Fear ${this._fear} / ${this._max}`, this._fear / this._max, 1);
            }
        }
    }
}
