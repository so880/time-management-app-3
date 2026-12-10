/**
 * スプレッドシート連携（第1段階）：シートの読み書きの道具（2026-11-30）
 *
 * - シートの ID はコードに書かない。スクリプト プロパティ SHEET_ID に本人が入れる（docs/SHEET_SETUP.md）
 * - 列は1行目の見出しの名前で引く。行は ID 列で探す（行番号は人が並べ替えると変わるため）
 * - 人やチャットの Claude はロックの外でシートを書き換える。そのため行番号で書く・消す直前に、その行の ID（ID の無い行は
 *   名前など）を読み直して確かめ、違えば探し直す。見つからなければ何も書かずに「row moved」で止める（次の回にやり直す）。
 *   新しい行を足すときは、書く前にその行の数式でない列が空かを確かめ、空でなければ読み直して下に足す
 * - 数式の列（1行目か2行目に数式がある列と、見出しが「外れ度」の列）には書かない。
 *   新しい行は、数式の列をまたがない続いた範囲ごとに書く（appendRow・行全体の setValues は使わない）
 * - 最後の行は getLastRow ではなく、数式でない列に中身がある最後の行で決める
 *   （ARRAYFORMULA が下まで空の文字を出していると、getLastRow がその下まで数えることがあるため）
 * - 列の種類（sheet_logic.gs の colKind_）ごとの読み書き：
 *   日付 … 値（Date）を受け取り、シートのタイムゾーン（Asia/Tokyo）で 'yyyy-MM-dd' にする。文字で入っていても読めるものは読む。
 *          書くときは東京の0時の Date（列の表示形式に関係なく日付として入る。列が文字の書式なら日付の書式にしてから書く）
 *   時刻 … 表示の文字で読む（時刻だけのセルの値は 1899-12-30 の Date になり、その年の東京の時差（地方時）で秒がずれうるため。
 *          表示の文字で読めなければ値から +09:00 で計算する）。書くときは 'HH:mm' の文字
 *   数   … 値。書くときも数
 *   文字 … 表示の文字で読む。書くときはそのセルを文字の書式（@）にしてから書く（日付・数・真偽に変わらない）。
 *          先頭が = + - @ なら ' を付ける（数式として読まれない）
 * - 書き込みはスクリプトのロック（LockService）の中で行い、同じ依頼（req_id）は2回実行しない
 */

const SHEET_ID_PROP = 'SHEET_ID';
const SHEET_CAP_PROP = 'SHEET_DAILY_CAP_MIN';
const SHEET_PENDING_PROP = 'SHEET_PENDING_DONE';     // スマホで「完了」を押したやること（PC が確かめるまで完了にしない）
const SHEET_CAL_RETRY_PROP = 'SHEET_CAL_RETRY';      // 【完了 m/d】を付けられなかった予定（次の写しでやり直す）
// 写してよいか。値は確定したときの SHEET_ID（シートのコピーで試したあと本物に切り替えても、本物で確定するまでは写さない）
const SHEET_TASK_CAL_PROP = 'SHEET_TASK_CAL_ON';     // やることの締切をカレンダーへ（照合の確定で入る）
const SHEET_EVENT_CAL_PROP = 'SHEET_EVENT_CAL_ON';   // 予定をカレンダーへ（取り込みの確定で入る）
const SHEET_LOCK_WAIT_MS = 20000;
const SHEET_REQ_CACHE_SEC = 21600;                   // 同じ依頼を覚えておく長さ（CacheService の上限の6時間）
const SHEET_PROP_MAX_BYTES = 8000;                   // プロパティの1つの値の上限（9KB）より少し小さく
const SHEET_TZ = 'Asia/Tokyo';
const SHEET_TEXT_FORMAT = '@';                       // 文字の書式（Sheets の数の書式で、入力をそのまま文字として出す）
const SHEET_DATE_FORMAT = 'yyyy-mm-dd';

/** 今日（東京）'yyyy-MM-dd' */
function todayJst_() {
  return Utilities.formatDate(new Date(), SHEET_TZ, 'yyyy-MM-dd');
}

/** いま（東京）'yyyy-MM-dd HH:mm' */
function nowJst_() {
  return Utilities.formatDate(new Date(), SHEET_TZ, 'yyyy-MM-dd HH:mm');
}

/** 東京の日時の Date（ymd 'yyyy-MM-dd'、hm 'HH:mm' か ''） */
function jstDate_(ymd, hm) {
  return new Date(ymd + 'T' + (hm || '00:00') + ':00+09:00');
}

function isDate_(v) {
  return Object.prototype.toString.call(v) === '[object Date]' && !isNaN(v.getTime());
}

/** シートを開く。SHEET_ID が無ければ例外（呼び出し側でエラーの返事にする） */
function openBook_(all) {
  // all：dispatch_ がまとめて読んだプロパティ（あれば読み直さない。1日の読み書きの回数を使いすぎないため）
  const id = all ? all[SHEET_ID_PROP] : PropertiesService.getScriptProperties().getProperty(SHEET_ID_PROP);
  if (!id) throw new Error(SHEET_NOT_SET_ERROR);
  return SpreadsheetApp.openById(id);
}
/** SHEET_ID が無いときのエラーの文（アプリはこの文の頭で「まだつながっていません」を見分ける） */
const SHEET_NOT_SET_ERROR = 'スクリプト プロパティ SHEET_ID が未設定です';

/** タブを読む。返す表：{ book, sheet, name, header（1行目の文字）, map（見出し→列）, formulaCols,
 *  rows: [{r（行番号）, d（表示の文字）, v（値）}], lastRow, width, tz, today }。
 *  必要な見出しが無ければ例外（何も書かないうちに止める） */
function readTable_(book, tabName, required) {
  const sheet = book.getSheetByName(tabName);
  if (!sheet) throw new Error('タブ「' + tabName + '」がありません');
  const width = Math.max(1, sheet.getLastColumn());
  const height = Math.max(1, sheet.getLastRow());
  const range = sheet.getRange(1, 1, height, width);
  const disp = range.getDisplayValues();
  const vals = range.getValues();
  const map = headerMap_(disp[0]);
  const missing = missingHeaders_(map, required || []);
  if (missing.length) throw new Error('タブ「' + tabName + '」に見出しがありません：' + missing.join('、'));
  // 1行目と2行目に数式がある列（ARRAYFORMULA の列など）
  const formulas = sheet.getRange(1, 1, Math.min(2, height), width).getFormulas();
  const formulaCols = [];
  for (let c = 0; c < width; c++) {
    if (formulas.some(function (row) { return row[c] !== ''; })) formulaCols.push(c);
  }
  SHEET_FORMULA_HEADERS.forEach(function (h) {
    const c = colOf_(map, h);
    if (c >= 0 && formulaCols.indexOf(c) < 0) formulaCols.push(c);
  });
  const rows = [];
  let lastRow = 1;
  for (let i = 1; i < disp.length; i++) {
    if (!rowUsed_(disp[i], formulaCols)) continue;
    rows.push({ r: i + 1, d: disp[i], v: vals[i] });
    lastRow = i + 1;
  }
  return {
    book: book, sheet: sheet, name: tabName, required: required || [], header: disp[0], map: map,
    formulaCols: formulaCols, rows: rows, lastRow: lastRow, width: width,
    tz: book.getSpreadsheetTimeZone() || SHEET_TZ, today: todayJst_(),
  };
}

/** 数式でない列に中身があるか */
function rowUsed_(cells, formulaCols) {
  for (let c = 0; c < cells.length; c++) {
    if (formulaCols.indexOf(c) < 0 && cells[c] !== '' && cells[c] !== null && cells[c] !== undefined) return true;
  }
  return false;
}

/** 表を読み直す（同じタブ・同じ必要な見出し） */
function rereadTable_(table) {
  return readTable_(table.book, table.name, table.required);
}

/** 1つのセルを列の種類に合わせて読む。日付は 'yyyy-MM-dd'、時刻は 'HH:mm'（読めなければ表示の文字のまま。
 *  自己点検が「読めない値」として出す）、数は数か文字、真偽（了承）は値そのもの、文字は表示の文字 */
function cellValue_(table, kind, value, display) {
  if (kind === 'bool') return value;
  if (kind === 'number') return typeof value === 'number' ? value : display;
  if (kind === 'date') {
    if (isDate_(value) && value.getFullYear() >= 1900) return Utilities.formatDate(value, table.tz, 'yyyy-MM-dd');
    return normDateLoose_(display, table.today) || display;
  }
  if (kind === 'time') {
    const t = normTime_(display);
    if (t) return t;
    if (isDate_(value)) {
      const min = Math.round((((value.getTime() + 9 * 3600000) % 86400000) + 86400000) % 86400000 / 60000) % 1440;
      return pad2_(Math.floor(min / 60)) + ':' + pad2_(min % 60);
    }
    return display;
  }
  return display;
}

/** 表の1行を { 見出し: 値 } にする（見出しの名前は SHEET_HEADERS の書き方で返す。値は cellValue_ の形） */
function rowObject_(table, row, names) {
  const o = {};
  names.forEach(function (n) {
    const c = colOf_(table.map, n);
    o[n] = c >= 0 ? cellValue_(table, colKind_(n), row.v[c], row.d[c]) : '';
  });
  return o;
}

/** ID で行を探す（いくつでも）。ID は idKey_ でそろえて比べる */
function findRows_(table, id) {
  const c = colOf_(table.map, 'ID');
  const want = idKey_(id);
  if (c < 0 || !want) return [];
  return table.rows.filter(function (row) { return idKey_(row.d[c]) === want; });
}

/** ID で行を探す（無ければ null。同じ ID が2行以上あっても最初の行） */
function findRow_(table, id) {
  return findRows_(table, id)[0] || null;
}

/** ID で1行だけを探す。{ row } か { error }（無い・同じ ID が2行以上） */
function findUniqueRow_(table, id, notFound) {
  const rows = findRows_(table, id);
  if (!rows.length) return { error: notFound || 'not found' };
  if (rows.length > 1) return { error: 'duplicate id: ' + idKey_(id) + '（写しが次の回に下の行の番号を振り直します）' };
  return { row: rows[0] };
}

/** ID の列の値の一覧 */
function idsOf_(table) {
  const c = colOf_(table.map, 'ID');
  return c < 0 ? [] : table.rows.map(function (row) { return row.d[c]; });
}

/** 書く値を列の種類に合わせて作る（日付 → 東京の0時の Date、時刻 → 'HH:mm'、数 → 数、文字 → 数式にならない文字） */
function cellToWrite_(name, value) {
  if (value === undefined || value === null || value === '') return '';
  const kind = colKind_(name);
  if (kind === 'date') {
    const ymd = normDate_(value);
    if (!ymd) throw new Error('「' + name + '」に日付でない値を書こうとしました');
    return jstDate_(ymd, '');
  }
  if (kind === 'time') return normTime_(value) || String(value);
  if (kind === 'number' || kind === 'bool') return value;
  return safeCell_(String(value));
}

/** 書く前に、列の種類に合わせてセルの書式をそろえる（文字の列は @。日付の列は、文字の書式になっていれば日付の書式に） */
function prepareFormats_(sheet, r, n, c, name) {
  const kind = colKind_(name);
  const range = sheet.getRange(r, c + 1, n, 1);
  if (kind === 'text') range.setNumberFormat(SHEET_TEXT_FORMAT);
  else if (kind === 'date' && range.getNumberFormat() === SHEET_TEXT_FORMAT) range.setNumberFormat(SHEET_DATE_FORMAT);
}

/** 書く列を確かめる（数式の列・無い見出しがあれば例外）。{ 列番号: 見出し } を返す */
function writeCols_(table, names) {
  const cols = {};
  names.forEach(function (name) {
    if (!writableCol_(name, table.formulaCols, table.map)) {
      throw new Error('タブ「' + table.name + '」の「' + name + '」には書けません（無い見出し・数式の列）');
    }
    cols[colOf_(table.map, name)] = name;
  });
  return cols;
}

/** 行 r の今の中身が expect（{ 見出し: 期待する文字 }。ID は idKey_ で比べる）と同じなら values を書いて true。違えば書かずに false */
function writeRowIf_(table, r, expect, values) {
  const cols = writeCols_(table, Object.keys(values));
  const now = table.sheet.getRange(r, 1, 1, table.width).getDisplayValues()[0];
  const same = Object.keys(expect).every(function (name) {
    const c = colOf_(table.map, name);
    if (c < 0) return false;
    return name === 'ID' ? idKey_(now[c]) === idKey_(expect[name]) : cellText_(now[c]) === cellText_(expect[name]);
  });
  if (!same) return false;
  colRuns_(Object.keys(cols).map(Number)).forEach(function (run) {
    run.forEach(function (c) { prepareFormats_(table.sheet, r, 1, c, cols[c]); });
    table.sheet.getRange(r, run[0] + 1, 1, run.length)
      .setValues([run.map(function (c) { return cellToWrite_(cols[c], values[cols[c]]); })]);
  });
  return true;
}

/** ID の行に書く。書く直前にその行の ID を読み直して確かめ、違えば表を読み直して探し直す。
 *  見つからない・2行以上ある・2回とも違うときは何も書かずに例外（row moved。次の回にやり直す）。書いた行番号を返す */
function writeRowById_(table, id, values) {
  let t = table;
  for (let attempt = 0; attempt < 2; attempt++) {
    const found = findUniqueRow_(t, id);
    if (found.error) throw new Error('row moved: ' + idKey_(id) + '（' + found.error + '）');
    if (writeRowIf_(t, found.row.r, { 'ID': id }, values)) return found.row.r;
    t = rereadTable_(table);
  }
  throw new Error('row moved: ' + idKey_(id));
}

/** 新しい行をいくつか、最後の行の下に足す（list：[{ 見出し: 値 }]）。足した行番号の一覧を返す。
 *  書く前に、その行の数式でない列が空かを確かめる。空でなければ（人が書いた）読み直して、その下に足す */
function appendRows_(table, list) {
  if (!list.length) return [];
  const names = {};
  list.forEach(function (values) { Object.keys(values).forEach(function (n) { names[n] = true; }); });
  const cols = writeCols_(table, Object.keys(names));
  const sheet = table.sheet;
  let first = table.lastRow + 1;
  for (let attempt = 0; ; attempt++) {
    const maxRows = sheet.getMaxRows();
    const need = first + list.length - 1;
    if (need > maxRows) sheet.insertRowsAfter(maxRows, need - maxRows);
    const now = sheet.getRange(first, 1, list.length, table.width).getDisplayValues();
    if (!now.some(function (cells) { return rowUsed_(cells, table.formulaCols); })) break;
    if (attempt >= 2) throw new Error('row moved: 足す場所に書き込みがありました（タブ「' + table.name + '」）');
    first = rereadTable_(table).lastRow + 1;
  }
  colRuns_(Object.keys(cols).map(Number)).forEach(function (run) {
    run.forEach(function (c) { prepareFormats_(sheet, first, list.length, c, cols[c]); });
    const block = list.map(function (values) {
      return run.map(function (c) { return cellToWrite_(cols[c], values[cols[c]]); });
    });
    sheet.getRange(first, run[0] + 1, list.length, run.length).setValues(block);
  });
  const added = [];
  for (let i = 0; i < list.length; i++) added.push(first + i);
  table.lastRow = first + list.length - 1;
  return added;
}

/** ID の行を消す。消す直前にその行の ID を読み直して確かめる（違えば読み直して探し直す。見つからなければ何もしない）。
 *  消した（または、もう無い）なら true */
function deleteRowById_(table, id) {
  let t = rereadTable_(table);
  for (let attempt = 0; attempt < 2; attempt++) {
    const rows = findRows_(t, id);
    if (!rows.length) return true;
    if (rows.length > 1) throw new Error('duplicate id: ' + idKey_(id));
    const r = rows[0].r;
    const c = colOf_(t.map, 'ID');
    if (idKey_(t.sheet.getRange(r, c + 1).getDisplayValue()) === idKey_(id)) {
      deleteRow_(t, r);
      return true;
    }
    t = rereadTable_(table);
  }
  throw new Error('row moved: ' + idKey_(id));
}

/** 1行を消す。その行に数式がある（ARRAYFORMULA の元のセルがある2行目など）ときは行を消さず、
 *  すぐ下の行の数式でない列の値をその行へ写してから、下の行を消す（動かすのは1行だけ。数式は残る）。
 *  下の行が無い・下の行の数式でない列にも数式があるときは、その行の数式でない列の中身だけを消す */
function deleteRow_(table, r) {
  const sheet = table.sheet;
  const width = table.width;
  const rowFormulas = sheet.getRange(r, 1, 1, width).getFormulas()[0];
  if (!rowFormulas.some(function (f) { return f !== ''; })) {
    sheet.deleteRow(r);
    return;
  }
  const writable = [];
  for (let c = 0; c < width; c++) if (table.formulaCols.indexOf(c) < 0) writable.push(c);
  const runs = colRuns_(writable);
  const next = sheet.getRange(r + 1, 1, 1, width);
  const nextUsed = rowUsed_(next.getDisplayValues()[0], table.formulaCols);
  const nextFormulas = next.getFormulas()[0];
  const nextHasFormula = writable.some(function (c) { return nextFormulas[c] !== ''; });
  if (nextUsed && !nextHasFormula) {
    runs.forEach(function (run) {
      const vals = sheet.getRange(r + 1, run[0] + 1, 1, run.length).getValues();
      const fmts = sheet.getRange(r + 1, run[0] + 1, 1, run.length).getNumberFormats();
      sheet.getRange(r, run[0] + 1, 1, run.length).setNumberFormats(fmts).setValues(vals);
    });
    sheet.deleteRow(r + 1);
    return;
  }
  runs.forEach(function (run) { sheet.getRange(r, run[0] + 1, 1, run.length).clearContent(); });
}

/* ===== スクリプト プロパティに置く小さな値 ===== */

function readJsonProp_(key, fallback) {
  const raw = PropertiesService.getScriptProperties().getProperty(key);
  if (!raw) return fallback;
  try { return JSON.parse(raw); } catch (err) { return fallback; }
}

/** JSON にして保存する。1つの値の上限（9KB）に収まらなければ保存せずに false */
function writeJsonProp_(key, value) {
  const raw = JSON.stringify(value);
  if (utf8Bytes_(raw) > SHEET_PROP_MAX_BYTES) return false;
  PropertiesService.getScriptProperties().setProperty(key, raw);
  return true;
}

/** 1日あたりの必要時間の上限（分）。プロパティが無い・おかしいときは初期値 */
function dailyCap_() {
  return normCap_(PropertiesService.getScriptProperties().getProperty(SHEET_CAP_PROP));
}

/** 写しがオンか（確定したシートと、いまの SHEET_ID が同じとき） */
function calSyncOn_(prop) {
  const props = PropertiesService.getScriptProperties();
  const id = props.getProperty(SHEET_ID_PROP);
  return !!id && props.getProperty(prop) === id;
}

/** 写しをオンにする（いまの SHEET_ID を入れる） */
function setCalSyncOn_(prop) {
  const props = PropertiesService.getScriptProperties();
  props.setProperty(prop, props.getProperty(SHEET_ID_PROP) || '');
}

/* ===== 書き込みの守り ===== */

/** 書き込みの口の共通の入口：
 *  1. req_id が無い・形が違えば断る（同じ依頼の二重実行を防ぐため、書き込みには必須）
 *  2. 同じ役・同じ req_id の結果を覚えていれば、もう一度は実行せずに前の結果を返す（duplicate: true）
 *  3. スクリプトのロックを取ってから fn を実行する（取れなければ busy。何も書かない）
 *  ctx：{ role, action }（どの口・どの役からの書き込みか。第5段階の「書き換えの記録」に使える形） */
function withSheetWrite_(ctx, body, fn) {
  const reqId = cleanReqId_(body && body.req_id);
  if (!reqId) return { ok: false, error: 'req_id required' };
  const cache = CacheService.getScriptCache();
  const key = 'sheetreq_' + ctx.role + '_' + reqId;
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(SHEET_LOCK_WAIT_MS)) return { ok: false, error: 'busy. try again later' };
  try {
    const seen = cache.get(key);
    if (seen) {
      const prev = JSON.parse(seen);
      prev.duplicate = true;
      return prev;
    }
    let result;
    try {
      result = fn(ctx);
    } catch (err) {
      result = { ok: false, error: sheetError_(err) };
    }
    SpreadsheetApp.flush();
    if (result && result.ok) {
      cache.put(key, JSON.stringify(result), SHEET_REQ_CACHE_SEC);
      noteWrite_(ctx, result);
    }
    return result;
  } finally {
    lock.releaseLock();
  }
}

/** 読むだけの口の共通の入口（ロックは取らない。失敗はエラーの返事にする） */
function withSheetRead_(fn) {
  try {
    return fn();
  } catch (err) {
    return { ok: false, error: sheetError_(err) };
  }
}

/** 例外をエラーの文にする（シートの中身・合言葉は入れない。決まった形の文だけ） */
function sheetError_(err) {
  const m = String(err && err.message || err || 'error');
  return m.slice(0, 200);
}

/** 書き込みの出どころを実行ログに残す（口・役・ID だけ。中身は残さない） */
function noteWrite_(ctx, result) {
  console.log('sheet write: ' + ctx.action + ' by ' + ctx.role + (result.id ? ' ' + result.id : ''));
}
