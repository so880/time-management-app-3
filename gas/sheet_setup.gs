/**
 * スプレッドシート連携（第1段階）：本人がエディタで実行する関数（2026-11-30）
 * 手順は docs/SHEET_SETUP.md。どれも引数を使わず、データを返さない（結果は実行ログにだけ出す）。
 *
 *  sheetPrepareTabs    … 「予定」タブが無ければ作る。「完了・やめたもの」に ID・締切日の列が無ければ右に足し、見やすい書式にする
 *  sheetSelfCheck      … 見出し・数式の列・タイムゾーン・共有の設定を確かめ、カレンダーへ写す予定を「作らずに一覧だけ」出す
 *  sheetImportPreview  … メインのカレンダーの今日〜2027-03-31 の予定を「取込候補」タブに書く（「予定」タブには書かない）
 *  sheetImportConfirm  … 「取込候補」で了承に印を付けた行だけを「予定」タブに足す。このあと予定の写しが動き始める
 *  sheetMatchPreview   … やることと、カレンダーにすでにある締切の予定の組み合わせの候補を「照合候補」タブに書く
 *                         （先に ID の空の行へ ID を付け、重なった ID を振り直す。他人の予定・繰り返しの予定は候補にしない）
 *  sheetMatchConfirm   … 「照合候補」で了承に印を付けた行だけ、やることのカレンダーIDを埋める（予定には印を付けない）。
 *                         このあと締切の写しが動き始める
 *  sheetInstallTriggers・sheetRemoveTriggers・sheetSyncTrigger・sheetSyncResume … sheet_calendar.gs
 * 実行ログには件数と ID だけを出す（やること・予定の題名は出さない）。
 *
 * 同じ準備は PC の合言葉の口からもできる（2026-12-03。sheet_api.gs：sheet_prepare_tabs・sheet_self_check・sheet_id_set、
 * sheet_calendar.gs の口：sheet_triggers_install・sheet_triggers_remove・sheet_sync_resume）。
 * 中身は「_」で終わる共通の関数（prepareTabs_・selfCheck_・sheetIdSet_ など）で、エディタの関数と口の両方から呼ぶ。
 *
 * Apps Script では名前が「_」で終わらない関数はウェブアプリのページから呼べてしまうので、
 * 最初に requireOwner_（gas_bridge.gs）で「持ち主がエディタかトリガーで実行している」ことを確かめる。
 * 候補を書く関数は、候補のタブにすでに行があれば書かない（了承の印を消さないため。作り直すときはタブを消す）。
 */

function sheetPrepareTabs() {
  runEditor_('タブの準備', prepareTabs_);
}

function sheetSelfCheck() {
  if (!requireOwner_()) return;
  selfCheck_().lines.forEach(function (s) { Logger.log(s); });
}

function sheetImportPreview() {
  runEditor_('取り込みの候補', importPreview_);
}

function sheetImportConfirm() {
  runEditor_('取り込みの確定', importConfirm_);
}

function sheetMatchPreview() {
  runEditor_('照合の候補', matchPreview_);
}

function sheetMatchConfirm() {
  runEditor_('照合の確定', matchConfirm_);
}

/** エディタから実行する関数の共通の形：持ち主か確かめ、ロックの中で実行し、結果を実行ログに出す */
function runEditor_(label, fn) {
  if (!requireOwner_()) return;
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const r = fn();
    SpreadsheetApp.flush();
    Logger.log(label + '：' + (r.ok ? '完了' : '止めました') + ' ' + JSON.stringify(r));
  } catch (err) {
    Logger.log(label + '：失敗 ' + sheetError_(err));
  } finally {
    lock.releaseLock();
  }
}

/* ===== タブの準備 ===== */

function prepareTabs_() {
  const book = openBook_();
  const did = [];
  [SHEET_TABS.TASKS, SHEET_TABS.DONE, SHEET_TABS.MEMO].forEach(function (name) {
    if (!book.getSheetByName(name)) throw new Error('タブ「' + name + '」がありません（名前を確かめてください）');
  });
  // 完了・やめたもの：右に ID・締切日（無いものだけ）
  const done = book.getSheetByName(SHEET_TABS.DONE);
  const doneHead = done.getRange(1, 1, 1, Math.max(1, done.getLastColumn())).getDisplayValues()[0];
  const missing = missingHeaders_(headerMap_(doneHead), ['ID', '締切日']);
  if (missing.length) {
    const col = done.getLastColumn() + 1;
    if (done.getMaxColumns() < col + missing.length - 1) done.insertColumnsAfter(done.getMaxColumns(), missing.length);
    done.getRange(1, col, 1, missing.length).setValues([missing]);
    did.push('完了・やめたもの に列を足しました：' + missing.join('、'));
  }
  formatTab_(done, { 'やること': 240, '振り返り': 240, '結果': 90 });
  // 予定：無ければ作る
  let events = book.getSheetByName(SHEET_TABS.EVENTS);
  if (!events) {
    events = book.insertSheet(SHEET_TABS.EVENTS);
    events.getRange(1, 1, 1, SHEET_HEADERS.EVENTS.length).setValues([SHEET_HEADERS.EVENTS]);
    // 列の書式：日付は yyyy-mm-dd、開始・終了は hh:mm（時刻）、ほかは文字（@）
    SHEET_HEADERS.EVENTS.forEach(function (h, i) {
      const kind = colKind_(h);
      events.getRange(2, i + 1, events.getMaxRows() - 1, 1)
        .setNumberFormat(kind === 'date' ? SHEET_DATE_FORMAT : (kind === 'time' ? 'hh:mm' : SHEET_TEXT_FORMAT));
    });
    did.push('予定 タブを作りました');
  }
  formatTab_(events, { '予定': 240, 'メモ': 200, '場所': 120 });
  return { ok: true, done: did };
}

/** 見出しの固定・折り返し・列幅（widths：{ 見出し: 幅 }） */
function formatTab_(sheet, widths) {
  sheet.setFrozenRows(1);
  const width = Math.max(1, sheet.getLastColumn());
  sheet.getRange(1, 1, 1, width).setFontWeight('bold');
  sheet.getRange(1, 1, sheet.getMaxRows(), width).setWrap(true);
  const map = headerMap_(sheet.getRange(1, 1, 1, width).getDisplayValues()[0]);
  Object.keys(widths).forEach(function (h) {
    const c = colOf_(map, h);
    if (c >= 0) sheet.setColumnWidth(c + 1, widths[h]);
  });
}

/* ===== 自己点検 ===== */

/** 自己点検。{ ok, lines（文の一覧）, summary（PC のツールの status が使う短いまとめ） } を返す。
 *  文には件数・ID・日付・設定済みかどうかだけを書く（やること・予定・メモの題名や中身、合言葉・シートの ID は書かない） */
function selfCheck_() {
  const props = PropertiesService.getScriptProperties();
  const lines = [];
  const log = function (s) { lines.push(String(s)); };
  const summary = { sheet_set: !!props.getProperty(SHEET_ID_PROP), sheet_name: '', triggers: syncTriggerCount_(),
    halted: !!readJsonProp_(SHEET_SYNC_HALT_PROP, null), event_sync: calSyncOn_(SHEET_EVENT_CAL_PROP),
    task_sync: calSyncOn_(SHEET_TASK_CAL_PROP), token_rotation_pending: !!pcNextOf_(props.getProperties() || {}, nowMs_()) };
  const done = function () { return { ok: true, lines: lines, summary: summary }; };
  log('== 自己点検（版 ' + SCRIPT_VERSION + '）==');
  log('スクリプトのタイムゾーン：' + Session.getScriptTimeZone() + '（Asia/Tokyo であること）');
  ['TOKEN_HMAC_KEY', 'TOKEN_PC', 'TOKEN_PHONE', 'SHEET_ID'].forEach(function (k) {
    const v = props.getProperty(k);
    const ok = k === 'TOKEN_PC' ? pcTokenReady_(v) : !!v;
    log('プロパティ ' + k + '：' + (ok ? '設定済み' : '未設定') +
      (k === 'TOKEN_PC' && ok && v.length < 32 ? '（32文字より短いです。長いものに替えてください）' : ''));
  });
  log('TOKEN_PC の入れ替え：' + (summary.token_rotation_pending ? '途中（確かめ待ち。10分で古い値に戻ります）' : 'なし'));
  let book;
  try {
    book = openBook_();
  } catch (err) {
    log('シートを開けません：' + sheetError_(err));
    return done();
  }
  summary.sheet_name = String(book.getName ? book.getName() : '');
  log('シートのタイムゾーン：' + book.getSpreadsheetTimeZone() + '（Asia/Tokyo であること）');
  try {
    const access = DriveApp.getFileById(book.getId()).getSharingAccess();
    log('シートのリンク共有：' + access + (String(access) === 'PRIVATE' ? '（OK）' : '（注意：リンクを知っている人が開けます。共有を「制限付き」にしてください）'));
  } catch (err) {
    log('共有の設定を確かめられませんでした');
  }
  const tabs = [['TASKS', SHEET_TABS.TASKS], ['DONE', SHEET_TABS.DONE], ['MEMO', SHEET_TABS.MEMO], ['EVENTS', SHEET_TABS.EVENTS]];
  const tables = {};
  tabs.forEach(function (pair) {
    const key = pair[0], name = pair[1];
    try {
      const t = readTable_(book, name, SHEET_HEADERS[key]);
      tables[key] = t;
      const formulaNames = t.formulaCols.map(function (c) {
        return t.sheet.getRange(1, c + 1).getDisplayValue() || ('列' + (c + 1));
      });
      log('タブ「' + name + '」：見出し OK・データ ' + t.rows.length + ' 行・書き込まない列（数式）：' +
        (formulaNames.length ? formulaNames.join('、') : 'なし'));
      if (SHEET_FORMULA_HEADERS.some(function (h) { return colOf_(t.map, h) >= 0; })) {
        const c = colOf_(t.map, '外れ度');
        const f = t.sheet.getRange(1, c + 1, Math.min(2, t.sheet.getMaxRows()), 1).getFormulas();
        log('  「外れ度」の数式：' + (f.some(function (r) { return r[0] !== ''; }) ? 'あり（書き込みません）' : '見つかりません（数式が消えていないか確かめてください）'));
      }
      checkIds_(t, key, log);
    } catch (err) {
      log('タブ「' + name + '」：' + sheetError_(err));
    }
  });
  if (tables.TASKS) checkTaskDates_(tables.TASKS, log);
  log('上限（1日あたりの必要時間）：' + dailyCap_() + ' 分');
  log('予定の写し：' + (calSyncOn_(SHEET_EVENT_CAL_PROP) ? 'オン' : 'オフ（このシートで取り込みを確定するとオン）') +
    '／締切の写し：' + (calSyncOn_(SHEET_TASK_CAL_PROP) ? 'オン' : 'オフ（このシートで照合を確定するとオン）'));
  const triggers = ScriptApp.getProjectTriggers().filter(function (t) { return t.getHandlerFunction() === SHEET_SYNC_HANDLER; });
  log('写しのトリガー：' + (triggers.length ? triggers.length + ' 件' : 'まだありません'));
  log('スマホで完了を押した（保留の）やること：' + readJsonProp_(SHEET_PENDING_PROP, []).length + ' 件');
  const halt = readJsonProp_(SHEET_SYNC_HALT_PROP, null);
  log('写しの止め具：' + (halt ? 'かかっています（' + halt.at + '・' + halt.why + '。原因を直してから sheetSyncResume を実行）' : 'なし'));
  log('【完了】のやり直しの一覧：' + readJsonProp_(SHEET_CAL_RETRY_PROP, []).length + ' 件');
  if (!tables.TASKS || !tables.DONE || !tables.EVENTS) {
    log('写す予定の一覧は、上のタブの問題を直してから出します');
    return done();
  }
  const r = syncSheetToCalendar_(true);
  log('ID の空の行：' + r.ids_added + ' 行・重なった ID：' + r.ids_renumbered + ' 行（写しのときに ID を付ける・下の行を振り直す）');
  log('== カレンダーへ写す予定（作らずに一覧だけ）：' + r.plan.length + ' 件 ==');
  // 題名は出さない（ID・日付・時刻だけ。中身はシートで ID を見て確かめる）
  r.plan.slice(0, 80).forEach(function (p) {
    log((p.kind === 'deadline' ? '締切 ' : '予定 ') + p.id + ' ' + p.date + ' ' +
      (p.allday ? '終日' : (p.start === p.end ? p.start + '（長さ0分）' : p.start + '〜' + p.end)) +
      (p.kind === 'deadline' ? '（通知：前日 ' + DEADLINE_REMIND_HM + '）' : ''));
  });
  if (r.plan.length > 80) log('…ほか ' + (r.plan.length - 80) + ' 件');
  log('== 自己点検おわり ==');
  return done();
}

/* ===== シートの ID の設定（PC の口 sheet_id_set。2026-12-03） ===== */

const SHEET_ID_RE = /^[A-Za-z0-9_-]{25,100}$/;

/** シートの ID を受け取り、確かめてから SHEET_ID に書く。確かめに失敗したら書かない：
 *  1. 形（英数字・-・_ の25〜100文字） 2. 開ける 3. 持ち主がいまの実行者（ウェブアプリは持ち主として動く）
 *  4. 必要なタブ（やること・完了・やめたもの・思考メモ）がある。
 *  返事に ID は入れない（設定済みかどうかと、シートの名前だけ）。エラーの文にも ID を入れない */
function sheetIdSet_(body) {
  const id = String((body && body.sheet_id) || '').trim();
  if (!SHEET_ID_RE.test(id)) return { ok: false, error: 'シートの ID の形が違います' };
  let book = null;
  try {
    book = SpreadsheetApp.openById(id);
  } catch (err) {
    book = null;
  }
  if (!book) return { ok: false, error: 'シートを開けません（ID と共有を確かめてください）' };
  let mine = false;
  try {
    const me = Session.getEffectiveUser().getEmail();
    const owner = DriveApp.getFileById(id).getOwner();
    mine = !!me && !!owner && owner.getEmail() === me;
  } catch (err) {
    mine = false;
  }
  if (!mine) return { ok: false, error: '持ち主が自分のシートであることを確かめられません' };
  const missing = [SHEET_TABS.TASKS, SHEET_TABS.DONE, SHEET_TABS.MEMO].filter(function (n) { return !book.getSheetByName(n); });
  if (missing.length) return { ok: false, error: 'タブがありません：' + missing.join('、') };
  const props = PropertiesService.getScriptProperties();
  const changed = props.getProperty(SHEET_ID_PROP) !== id;
  props.setProperty(SHEET_ID_PROP, id);
  return { ok: true, sheet: '設定済み', name: String(book.getName ? book.getName() : ''), changed: changed };
}

/** ID の重なり・形の違い・最大の番号 */
function checkIds_(t, key, log) {
  const prefix = { TASKS: SHEET_ID_PREFIX.TASK, DONE: SHEET_ID_PREFIX.TASK, MEMO: SHEET_ID_PREFIX.MEMO, EVENTS: SHEET_ID_PREFIX.EVENT }[key];
  const seen = {};
  const dup = [], bad = [];
  let empty = 0;
  idsOf_(t).forEach(function (id) {
    const s = idKey_(id);
    if (!s) { empty++; return; }
    if (idNumber_(s, prefix) === null) bad.push(s);
    if (seen[s]) dup.push(s);
    seen[s] = true;
  });
  log('  ID：次に付ける番号 ' + nextId_(prefix, idsOf_(t)) + '・空 ' + empty + '・形が違う ' + bad.length + (bad.length ? '（' + bad.slice(0, 5).join('、') + '）' : '') +
    '・重なり ' + dup.length + (dup.length ? '（' + dup.slice(0, 5).join('、') + '）' : ''));
}

/** やることの日付・時刻が読めるか（読めない行の ID を出す） */
function checkTaskDates_(t, log) {
  const badRows = [];
  t.rows.forEach(function (row) {
    const o = rowObject_(t, row, SHEET_HEADERS.TASKS);
    const bad = [];
    if (cellText_(o['締切日']) && !normDate_(o['締切日'])) bad.push('締切日');
    if (cellText_(o['やる日']) && !normDate_(o['やる日'])) bad.push('やる日');
    if (cellText_(o['締切時刻']) && !normTime_(o['締切時刻'])) bad.push('締切時刻');
    if (cellText_(o['目安(分)']) && parseMinutes_(o['目安(分)']) === null) bad.push('目安(分)');
    if (cellText_(o['やった時間(分)']) && parseMinutes_(o['やった時間(分)']) === null) bad.push('やった時間(分)');
    if (bad.length) badRows.push((cellText_(o['ID']) || ('行' + row.r)) + '（' + bad.join('・') + '）');
  });
  log('やることの日付・時刻・分数：' + (badRows.length ? '読めない値 ' + badRows.length + ' 行 ' + badRows.slice(0, 10).join('、') : 'すべて読めます'));
}

/* ===== 候補のタブ ===== */

/** 候補のタブを用意する（無ければ作る）。すでに行があれば null（了承の印を消さないため書かない） */
function candidateTab_(book, name, headers) {
  let sheet = book.getSheetByName(name);
  if (sheet && sheet.getLastRow() > 1) return null;
  if (!sheet) sheet = book.insertSheet(name);
  sheet.clear();
  sheet.getRange(1, 1, 1, headers.length).setValues([headers]).setFontWeight('bold');
  sheet.setFrozenRows(1);
  return sheet;
}

/** 候補の行を書く（1列目は了承のチェックボックス。ほかの列は文字のまま） */
function writeCandidates_(sheet, headers, rows) {
  if (!rows.length) return;
  const need = rows.length + 1;
  if (sheet.getMaxRows() < need) sheet.insertRowsAfter(sheet.getMaxRows(), need - sheet.getMaxRows());
  sheet.getRange(2, 2, rows.length, headers.length - 1).setNumberFormat('@');
  sheet.getRange(2, 1, rows.length, headers.length).setValues(rows.map(function (r) { return r.map(safeCell_); }));
  sheet.getRange(2, 1, rows.length, 1).insertCheckboxes();
}

/* ===== 予定の初回取り込み ===== */

function importPreview_() {
  const book = openBook_();
  const headers = SHEET_HEADERS.IMPORT;
  const sheet = candidateTab_(book, SHEET_TABS.IMPORT, headers);
  if (!sheet) return { ok: false, error: '取込候補タブにすでに行があります。作り直すときは、取込候補タブを消してから実行してください' };
  const events = readTable_(book, SHEET_TABS.EVENTS, SHEET_HEADERS.EVENTS);
  const known = eventKeys_(events);
  const today = todayJst_();
  const cal = CalendarApp.getDefaultCalendar();
  const list = cal.getEvents(jstDate_(today, ''), jstDate_(addDays_(SHEET_IMPORT_END, 1), ''));
  const skipped = {};
  const rows = [];
  list.forEach(function (ev) {
    const title = ev.getTitle() || '';
    let reason = importSkipReason_(title);
    if (!reason && sheetTagOf_(ev)) reason = 'シートから写した予定';
    const allday = ev.isAllDayEvent();
    const s = ev.getStartTime(), e = ev.getEndTime();
    const date = Utilities.formatDate(s, SHEET_TZ, 'yyyy-MM-dd');
    if (!reason && known[ev.getId() + '|' + date]) reason = 'すでに予定タブにある';
    if (reason) { skipped[reason] = (skipped[reason] || 0) + 1; return; }
    const endDate = Utilities.formatDate(allday ? new Date(e.getTime() - 1) : e, SHEET_TZ, 'yyyy-MM-dd');
    const parts = splitTitlePrefix_(title);
    const memo = endDate !== date ? '（' + (allday ? '終日 ' : '') + shortDate_(endDate) + ' まで）' : '';
    let recurring = false, mine = true;
    try { recurring = ev.isRecurringEvent(); } catch (err) { recurring = false; }
    try { mine = ev.isOwnedByMe(); } catch (err) { mine = true; }
    rows.push([false, date,
      allday ? '' : Utilities.formatDate(s, SHEET_TZ, 'HH:mm'),
      allday || endDate !== date ? '' : Utilities.formatDate(e, SHEET_TZ, 'HH:mm'),
      parts.category, parts.name || title, ev.getLocation() || '', memo,
      recurring ? 'はい' : '', mine ? 'はい' : 'いいえ（招待）', ev.getId(), '']);
  });
  writeCandidates_(sheet, headers, rows);
  return { ok: true, candidates: rows.length, skipped: skipped };
}

/** 予定タブにすでにある（カレンダーID｜日付）の組 */
function eventKeys_(events) {
  const known = {};
  events.rows.forEach(function (row) {
    const o = rowObject_(events, row, SHEET_HEADERS.EVENTS);
    const id = cellText_(o['カレンダーID']);
    if (id) known[id + '|' + normDate_(o['日付'])] = cellText_(o['ID']) || true;
  });
  return known;
}

function importConfirm_() {
  const book = openBook_();
  const cand = readTable_(book, SHEET_TABS.IMPORT, SHEET_HEADERS.IMPORT);
  const events = readTable_(book, SHEET_TABS.EVENTS, SHEET_HEADERS.EVENTS);
  const known = eventKeys_(events);
  const ids = idsOf_(events);
  const add = [];
  const marks = {};   // 候補の行番号 → 取込済みID に書く値
  cand.rows.forEach(function (row) {
    const o = rowObject_(cand, row, SHEET_HEADERS.IMPORT);
    if (!isApproved_(o['了承']) || cellText_(o['取込済みID'])) return;
    const calId = cellText_(o['カレンダーID']);
    const date = normDate_(o['日付']);
    if (!calId || !date) { marks[row.r] = '日付かカレンダーIDがありません'; return; }
    const key = calId + '|' + date;
    if (known[key]) { marks[row.r] = known[key] === true ? 'すでにあり' : known[key]; return; }
    const id = nextId_(SHEET_ID_PREFIX.EVENT, ids);
    ids.push(id);
    known[key] = id;
    marks[row.r] = id;
    add.push({
      'ID': id, '日付': date, '開始': normTime_(o['開始']), '終了': normTime_(o['終了']), '区分': cellText_(o['区分']),
      '予定': cellText_(o['予定']), '場所': cellText_(o['場所']), 'メモ': cellText_(o['メモ']), 'カレンダーID': calId,
    });
  });
  appendRows_(events, add);
  writeColumn_(cand, '取込済みID', marks);
  setCalSyncOn_(SHEET_EVENT_CAL_PROP);
  return { ok: true, added: add.length, event_sync: 'on' };
}

/** 候補のタブの1列に、行番号 → 値 をまとめて書く */
function writeColumn_(table, header, marks) {
  const rs = Object.keys(marks).map(Number);
  if (!rs.length) return;
  const c = colOf_(table.map, header) + 1;
  const top = Math.min.apply(null, rs), bottom = Math.max.apply(null, rs);
  const range = table.sheet.getRange(top, c, bottom - top + 1, 1);
  const vals = range.getValues();
  rs.forEach(function (r) { vals[r - top][0] = marks[r]; });
  range.setValues(vals);
}

/* ===== 既存のやることとカレンダーの締切の予定の照合 ===== */

function matchPreview_() {
  const book = openBook_();
  const headers = SHEET_HEADERS.MATCH;
  const old = book.getSheetByName(SHEET_TABS.MATCH);
  if (old && old.getLastRow() > 1) {
    return { ok: false, error: '照合候補タブにすでに行があります。作り直すときは、照合候補タブを消してから実行してください' };
  }
  // 先に ID を整える（ID の空の行が候補から漏れて、あとで写しが二重に締切を作らないように）
  const fixed = fixIds_(book, false);
  const sheet = candidateTab_(book, SHEET_TABS.MATCH, headers);
  const tasks = readTable_(book, SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
  const usedCal = {};
  const targets = [];
  tasks.rows.forEach(function (row) {
    const o = rowObject_(tasks, row, SHEET_HEADERS.TASKS);
    const calId = cellText_(o['カレンダーID']);
    if (calId) { usedCal[calId] = true; return; }
    const t = taskFromRow_(o);
    if (!t.name || !t.due || !t.id || t.status === TASK_DONE_STATUS) return;
    targets.push(t);
  });
  const excluded = { not_mine: 0, recurring: 0 };
  const result = { ok: true, tasks: targets.length, rows: 0, ids_added: fixed.added, ids_renumbered: fixed.renumbered, excluded: excluded };
  if (!targets.length) return result;
  const dues = targets.map(function (t) { return t.due; }).sort();
  const cal = CalendarApp.getDefaultCalendar();
  const byDate = {};
  cal.getEvents(jstDate_(dues[0], ''), jstDate_(addDays_(dues[dues.length - 1], 1), '')).forEach(function (ev) {
    if (usedCal[ev.getId()] || sheetTagOf_(ev)) return;   // すでにつながっている予定・写しが作った予定
    // 他人の予定・繰り返しの予定は候補にしない（完了のときに題名を書き換えられない・シリーズ全体を書き換えるおそれ）
    if (!ev.isOwnedByMe()) { excluded.not_mine++; return; }
    if (ev.isRecurringEvent()) { excluded.recurring++; return; }
    const date = Utilities.formatDate(ev.getStartTime(), SHEET_TZ, 'yyyy-MM-dd');
    (byDate[date] = byDate[date] || []).push({
      id: ev.getId(), title: ev.getTitle() || '', date: date,
      time: ev.isAllDayEvent() ? '終日' : Utilities.formatDate(ev.getStartTime(), SHEET_TZ, 'HH:mm'),
    });
  });
  const rows = [];
  targets.sort(compareTasks_).forEach(function (t) {
    const cands = (byDate[t.due] || []).map(function (ev) {
      const score = Math.min(100, matchScore_(t.name, ev.title) + (ev.title.indexOf('締切') >= 0 ? 10 : 0));
      return { ev: ev, score: score };
    }).filter(function (c) { return c.score >= MATCH_MIN_SCORE; })
      .sort(function (a, b) { return b.score - a.score; })
      .slice(0, MATCH_MAX_CANDIDATES);
    if (!cands.length) {
      rows.push([false, '', t.id, t.name, t.due, t.due_time, '（候補なし：了承しなければ、写しが新しく締切の予定を作ります）', '', '', '', '']);
      return;
    }
    cands.forEach(function (c) {
      rows.push([false, String(c.score), t.id, t.name, t.due, t.due_time, c.ev.title, c.ev.date, c.ev.time, c.ev.id, '']);
    });
  });
  writeCandidates_(sheet, headers, rows);
  result.rows = rows.length;
  return result;
}

/** 照合の確定：了承した行だけ、やることのカレンダーID を埋める。カレンダーの予定には何もしない（印も付けない） */
function matchConfirm_() {
  const book = openBook_();
  const cand = readTable_(book, SHEET_TABS.MATCH, SHEET_HEADERS.MATCH);
  let tasks = readTable_(book, SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
  const usedCal = {};
  tasks.rows.forEach(function (row) {
    const id = cellText_(row.d[colOf_(tasks.map, 'カレンダーID')]);
    if (id) usedCal[id] = true;
  });
  const marks = {};
  let linked = 0;
  cand.rows.forEach(function (row) {
    const o = rowObject_(cand, row, SHEET_HEADERS.MATCH);
    if (!isApproved_(o['了承']) || cellText_(o['確定済み'])) return;
    const calId = cellText_(o['カレンダーID']);
    if (!calId) { marks[row.r] = '候補なしの行です'; return; }
    const found = findUniqueRow_(tasks, o['ID'], 'やることにありません');
    if (found.error) { marks[row.r] = found.error.indexOf('duplicate') === 0 ? 'ID が重なっています' : found.error; return; }
    if (cellText_(found.row.d[colOf_(tasks.map, 'カレンダーID')])) { marks[row.r] = 'すでに入っています'; return; }
    if (usedCal[calId]) { marks[row.r] = 'ほかのやることで使っています'; return; }
    try {
      writeRowById_(tasks, o['ID'], { 'カレンダーID': calId });
    } catch (err) {
      marks[row.r] = '行が動いたため書きませんでした（もう一度実行してください）';
      return;
    }
    tasks = rereadTable_(tasks);
    usedCal[calId] = true;
    marks[row.r] = '確定';
    linked++;
  });
  writeColumn_(cand, '確定済み', marks);
  setCalSyncOn_(SHEET_TASK_CAL_PROP);
  return { ok: true, linked: linked, deadline_sync: 'on' };
}
