/**
 * Apps Script（gas/*.gs）を Node で読み込むための道具（テスト用。npm の追加なし：node:vm だけ）。
 *
 * - loadGas(fakes) … gas/ の .gs を全部、1つの場所（vm のコンテキスト）に順に読み込む（Apps Script と同じく、全部のファイルで名前を共有する）。
 *   読み込みで例外が出れば、文法の誤り・ファイルどうしの名前の重なりが分かる
 * - makeFakes() … Google の部品の作りもの（シート・カレンダー・プロパティ・キャッシュ・ロック・日付の書式・HMAC）。
 *   作りもののシートは、ARRAYFORMULA の列（数式の入った列の2行目より下）に値を書こうとすると例外を出す
 *   （本物のシートでは #REF! になり数式が壊れるため）。getLastRow は、数式の列があると最後の行まで数える（本物で起きうる最悪の形）
 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');

const GAS_DIR = path.resolve(__dirname, '..');

function gsFiles() {
  return fs.readdirSync(GAS_DIR).filter((f) => f.endsWith('.gs')).sort();
}

function loadGas(fakes) {
  const ctx = vm.createContext(Object.assign({ console: quietConsole() }, fakes || {}));
  for (const f of gsFiles()) {
    vm.runInContext(fs.readFileSync(path.join(GAS_DIR, f), 'utf8'), ctx, { filename: f });
  }
  return {
    ctx,
    /** コンテキストの中の名前（関数・定数）を取り出す */
    get: (name) => vm.runInContext(name, ctx),
  };
}

function quietConsole() {
  const logs = [];
  const add = (...a) => logs.push(a.join(' '));
  return { log: add, warn: add, error: add, info: add, logs };
}

/* ===== 日付の書式（東京の時刻で） ===== */
function formatDate(date, tz, fmt) {
  const parts = {};
  new Intl.DateTimeFormat('en-CA', {
    timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
    second: '2-digit', hourCycle: 'h23',
  }).formatToParts(date).forEach((p) => { parts[p.type] = p.value; });
  return fmt.replace(/'T'/g, 'T').replace('yyyy', parts.year).replace('MM', parts.month).replace('dd', parts.day)
    .replace('HH', parts.hour).replace('mm', parts.minute).replace('ss', parts.second);
}

/* ===== シート ===== */
class FakeRange {
  constructor(sheet, r, c, nr, nc) { Object.assign(this, { sheet, r, c, nr, nc }); }
  cells(fn) {
    const out = [];
    for (let i = 0; i < this.nr; i++) {
      const row = [];
      for (let j = 0; j < this.nc; j++) row.push(fn(this.r + i, this.c + j));
      out.push(row);
    }
    return out;
  }
  getDisplayValues() {
    const out = this.cells((r, c) => this.sheet.display(r, c));
    if (this.r === 1) this.sheet.hook('afterRead');   // 表を読んだ直後に人が編集する（テスト用）
    return out;
  }
  getValues() { return this.cells((r, c) => this.sheet.value(r, c)); }
  getFormulas() { return this.cells((r, c) => this.sheet.formula(r, c)); }
  getDisplayValue() { return this.sheet.display(this.r, this.c); }
  setValues(vals) {
    if (vals.length !== this.nr || vals.some((row) => row.length !== this.nc)) throw new Error('setValues: size');
    this.sheet.hook('beforeWrite');
    vals.forEach((row, i) => row.forEach((v, j) => this.sheet.put(this.r + i, this.c + j, v)));
    return this;
  }
  clearContent() { this.cells((r, c) => this.sheet.put(r, c, '')); return this; }
  setNumberFormat(f) { this.cells((r, c) => { this.sheet.fmt[r + ',' + c] = f; }); return this; }
  setNumberFormats(fs) { fs.forEach((row, i) => row.forEach((f, j) => { this.sheet.fmt[(this.r + i) + ',' + (this.c + j)] = f; })); return this; }
  getNumberFormat() { return this.sheet.fmt[this.r + ',' + this.c] || ''; }
  getNumberFormats() { return this.cells((r, c) => this.sheet.fmt[r + ',' + c] || ''); }
  setFontWeight() { return this; }
  setWrap() { return this; }
  insertCheckboxes() { return this; }
}

class FakeSheet {
  /** rows：2次元の配列（1行目は見出し）。arrayFormulaCol：ARRAYFORMULA が2行目にある列の番号（1から）か null */
  constructor(name, rows, arrayFormulaCol) {
    this.name = name;
    this.data = rows.map((r) => r.slice());
    this.formulaAt = {};   // 'r,c' → 数式
    this.arrayCol = arrayFormulaCol || null;
    if (this.arrayCol) this.formulaAt['2,' + this.arrayCol] = '=ARRAYFORMULA(1)';
    this.maxRows = Math.max(50, this.data.length + 5);
    this.maxCols = Math.max(...this.data.map((r) => r.length), 1);
    this.writes = 0;
    this.fmt = {};          // 'r,c' → 数の書式（'@' は文字）
    this.dateFmt = null;    // 日付の表示の形（関数。null なら yyyy/MM/dd）
  }
  /** 本物のシートと同じく、文字の書式（@）でないセルに書いた文字は、日付・時刻・数・真偽に読み替える */
  parse(r, c, v) {
    if (typeof v !== 'string' || this.fmt[r + ',' + c] === '@') return v;
    if (v.charAt(0) === "'") return v.slice(1);
    let m;
    if ((m = /^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/.exec(v))) return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], -9));
    if ((m = /^(\d{1,2})\/(\d{1,2})$/.exec(v))) return new Date(Date.UTC(new Date().getFullYear(), +m[1] - 1, +m[2], -9));
    if ((m = /^(\d{1,2}):(\d{2})(?::\d{2})?$/.exec(v))) return new Date(Date.UTC(1899, 11, 30, +m[1] - 9, +m[2]));
    if (/^(true|false)$/i.test(v)) return /^true$/i.test(v);
    if (/^-?\d+(\.\d+)?$/.test(v)) return Number(v);
    return v;
  }
  value(r, c) { return (this.data[r - 1] && this.data[r - 1][c - 1] !== undefined) ? this.data[r - 1][c - 1] : ''; }
  display(r, c) {
    if (this.arrayCol && c === this.arrayCol && r >= 2) return this.hasRow(r) ? '0%' : '';
    const v = this.value(r, c);
    if (Object.prototype.toString.call(v) === '[object Date]') {   // vm の中で作った Date も
      if (v.getUTCFullYear() < 1900) return formatDate(v, 'Etc/GMT-9', 'HH:mm:ss').replace(/^0(\d)/, '$1');
      return this.dateFmt ? this.dateFmt(v) : formatDate(v, 'Asia/Tokyo', 'yyyy/MM/dd');
    }
    return v === null || v === undefined ? '' : (typeof v === 'boolean' ? String(v).toUpperCase() : String(v));
  }
  hasRow(r) { return (this.data[r - 1] || []).some((v, i) => i + 1 !== this.arrayCol && v !== '' && v !== undefined); }
  formula(r, c) { return this.formulaAt[r + ',' + c] || ''; }
  put(r, c, v) {
    if (this.arrayCol && c === this.arrayCol && r >= 2) throw new Error('数式の列に書きました（' + this.name + ' 列' + c + ' 行' + r + '）');
    if (this.formulaAt[r + ',' + c]) throw new Error('数式のセルに書きました');
    while (this.data.length < r) this.data.push([]);
    this.data[r - 1][c - 1] = this.parse(r, c, v);
    if (c > this.maxCols) this.maxCols = c;
    this.writes++;
  }
  getName() { return this.name; }
  getRange(r, c, nr, nc) { return new FakeRange(this, r, c, nr || 1, nc || 1); }
  getLastRow() {
    if (this.arrayCol) return this.maxRows;   // ARRAYFORMULA が下まで空の文字を出しているとき
    let last = 1;
    this.data.forEach((row, i) => { if (row.some((v) => v !== '' && v !== undefined)) last = i + 1; });
    return last;
  }
  getLastColumn() { return this.maxCols; }
  getMaxRows() { return this.maxRows; }
  getMaxColumns() { return this.maxCols; }
  insertRowsAfter(after, n) { this.maxRows += n; }
  insertColumnsAfter(after, n) { this.maxCols += n; }
  /** テスト用：人の編集を、次の書き込み・削除の直前に1回だけ起こす（sheet.beforeWrite / beforeDelete に関数を入れる） */
  hook(name) {
    const f = this[name];
    if (f) { this[name] = null; f(this); }
  }
  /** テスト用：人が行を入れ替える（並べ替え） */
  swapRows(a, b) { const t = this.data[a - 1]; this.data[a - 1] = this.data[b - 1]; this.data[b - 1] = t; }
  deleteRow(r) {
    this.hook('beforeDelete');
    if (Object.keys(this.formulaAt).some((k) => Number(k.split(',')[0]) === r)) throw new Error('数式のある行を消しました');
    this.data.splice(r - 1, 1);
  }
  setFrozenRows() {}
  setColumnWidth() {}
  clear() { this.data = []; }
  /** テスト用：見出しの名前 → その列の値（2行目から、中身のある行だけ） */
  column(name) {
    const c = this.data[0].indexOf(name);
    return this.data.slice(1).filter((r) => r.some((v) => v !== '' && v !== undefined)).map((r) => r[c]);
  }
}

class FakeBook {
  constructor(sheets, name) { this.sheets = sheets; this.name = name || 'やること'; }
  getName() { return this.name; }
  getSheetByName(n) { return this.sheets.find((s) => s.name === n) || null; }
  insertSheet(n) { const s = new FakeSheet(n, [[]]); this.sheets.push(s); return s; }
  getId() { return 'book'; }
  getSpreadsheetTimeZone() { return 'Asia/Tokyo'; }
}

/* ===== カレンダー ===== */
class FakeEvent {
  constructor(cal, title, start, end, allday) {
    Object.assign(this, { cal, title, start, end, allday, tags: {}, reminders: [] });
    this.id = 'ev' + (++cal.seq) + '@google.com';
  }
  getId() { return this.id; }
  getTitle() { return this.title; }
  setTitle(t) { this.title = t; return this; }
  getStartTime() { return this.start; }
  getEndTime() { return this.end; }
  isAllDayEvent() { return this.allday; }
  getTag(k) { return this.tags[k] || null; }
  deleteEvent() { this.cal.events = this.cal.events.filter((e) => e !== this); }
  setTag(k, v) { this.tags[k] = v; return this; }
  removeAllReminders() { this.reminders = []; return this; }
  addPopupReminder(m) {
    if (m < 5 || m > 40320) throw new Error('reminder range');
    this.reminders.push(m); return this;
  }
  getLocation() { return this.location || ''; }
  getDescription() { return this.description || ''; }
  isRecurringEvent() { return !!this.recurring; }
  isOwnedByMe() { return this.owned !== false; }
  getDateCreated() { return new Date(0); }
}

class FakeCalendar {
  constructor() { this.events = []; this.seq = 0; this.failZeroLength = false; }
  hook() { const f = this.beforeCreate; if (f) { this.beforeCreate = null; f(); } }
  createEvent(title, s, e, opts) {
    this.hook();
    if (this.failZeroLength && s.getTime() === e.getTime()) throw new Error('zero length');
    const ev = new FakeEvent(this, title, s, e, false);
    Object.assign(ev, opts || {});
    this.events.push(ev); return ev;
  }
  createAllDayEvent(title, d, opts) {
    this.hook();
    const ev = new FakeEvent(this, title, d, new Date(d.getTime() + 86400000), true);
    Object.assign(ev, opts || {});
    this.events.push(ev); return ev;
  }
  getEvents(from, to) { return this.events.filter((e) => e.start < to && e.end > from || (e.start >= from && e.start < to)); }
  getEventById(id) { return this.events.find((e) => e.id === id) || null; }
  getName() { return 'main'; }
}

/* ===== そのほかの部品 ===== */
function makeFakes(opts) {
  const o = opts || {};
  const props = Object.assign({}, o.props || {});
  const cache = {};
  const book = o.book || new FakeBook([]);
  const cal = o.cal || new FakeCalendar();
  // トリガー（このプロジェクト・いまの利用者の分）。o.triggerFail なら作るときに例外（ウェブアプリから作れない場合のまね）
  const triggers = [];
  let triggerSeq = 0;
  // ドライブのファイルの持ち主（o.files：{ ID: { owner } }）。'script' はこのスクリプト、'book' は o.book
  const files = Object.assign({ script: { owner: 'owner' }, book: { owner: 'owner' } }, o.files || {});
  const fakes = {
    PropertiesService: {
      getScriptProperties: () => ({
        getProperty: (k) => (k in props ? props[k] : null),
        getProperties: () => Object.assign({}, props),
        setProperty: (k, v) => { props[k] = String(v); },
        deleteProperty: (k) => { delete props[k]; },
      }),
    },
    CacheService: { getScriptCache: () => ({ get: (k) => (k in cache ? cache[k] : null), put: (k, v) => { cache[k] = String(v); } }) },
    LockService: { getScriptLock: () => ({ tryLock: () => true, waitLock: () => {}, releaseLock: () => {} }) },
    SpreadsheetApp: {
      // o.books（{ ID: 本 }）があれば ID で開く（無い ID は例外）。無ければ今までどおり o.book
      openById: (id) => {
        if (!o.books) return book;
        if (!(id in o.books)) throw new Error('not found');
        return o.books[id];
      },
      flush: () => {},
    },
    DriveApp: {
      getFileById: (id) => {
        const f = files[id];
        if (!f) throw new Error('not found');
        return { getOwner: () => (f.owner ? { getEmail: () => f.owner } : null), getSharingAccess: () => 'PRIVATE' };
      },
    },
    CalendarApp: { getDefaultCalendar: () => cal },
    Session: {
      getActiveUser: () => ({ getEmail: () => o.activeUser || '' }),
      getEffectiveUser: () => ({ getEmail: () => 'owner' }),
      getScriptTimeZone: () => 'Asia/Tokyo',
    },
    ScriptApp: {
      getProjectTriggers: () => triggers.slice(),
      getScriptId: () => 'script',
      newTrigger: (fn) => {
        const b = {
          timeBased: () => b,
          everyMinutes: (m) => { b.every = m; return b; },
          create: () => {
            if (o.triggerFail) throw new Error('trigger cannot be created here');
            const uid = String(++triggerSeq);
            const t = { fn, every: b.every, getHandlerFunction: () => fn, getUniqueId: () => uid };
            triggers.push(t);
            return t;
          },
        };
        return b;
      },
      deleteTrigger: (t) => { const i = triggers.indexOf(t); if (i >= 0) triggers.splice(i, 1); },
      AuthMode: { FULL: 'FULL' },
    },
    Utilities: {
      formatDate,
      Charset: { UTF_8: 'utf8' },
      DigestAlgorithm: { SHA_256: 'sha256' },
      computeHmacSha256Signature: (v, k) => Array.from(crypto.createHmac('sha256', k).update(v).digest()),
      computeDigest: (alg, v) => Array.from(crypto.createHash('sha256').update(v).digest()),
      getUuid: () => crypto.randomUUID(),
      base64EncodeWebSafe: (b) => Buffer.from(b).toString('base64url'),
    },
    Logger: { log: () => {} },
  };
  return { fakes, props, cache, book, cal, triggers, files };
}

module.exports = { loadGas, makeFakes, FakeSheet, FakeBook, FakeCalendar, formatDate, gsFiles };
