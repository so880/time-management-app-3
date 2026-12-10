/**
 * スプレッドシート連携（第1段階）：アプリ・ショートカットから呼ぶ口（action）（2026-11-30）
 *
 * 入口は gas_bridge.gs の doPost・api（合言葉を確かめ、役ごとに許した口だけをここへ渡す）。
 * どの役にどの口を許すかは、ここの SHEET_ACTION_NAMES（PC）と SHEET_PHONE_ACTIONS（PHONE）。gas_bridge.gs の roleAllows_ が読む。
 * 口の一覧と入力・出力は docs/HANDOFF.md の「スプレッドシート連携」。
 *
 * - 読むだけの口：sheet_today・sheet_tasks・sheet_events・memo_list・task_pending_list
 * - 書く口：req_id が必須。スクリプトのロックの中で書き、同じ req_id は2回実行しない（sheet_store.gs の withSheetWrite_）
 * - スマホ（PHONE）の task_complete は「保留」に記録するだけ（行を移さない・状態を完了にしない）。
 *   PC が task_pending_list で読み、PC の task_complete で初めて完了にする
 */

const SHEET_ACTION_NAMES = [
  'sheet_today', 'sheet_tasks', 'sheet_events', 'memo_list', 'memo_add', 'memo_route',
  'task_complete', 'task_add_minutes', 'task_pending_list', 'task_pending_clear', 'sheet_cap_set',
  'sheet_import_preview', 'sheet_import_confirm', 'sheet_match_preview', 'sheet_match_confirm',
  // 準備（2026-12-03。エディタの sheetPrepareTabs・sheetSelfCheck・sheetInstallTriggers・sheetRemoveTriggers・sheetSyncResume と同じ中身。
  // sheet_id_set は SHEET_ID を確かめてから書く）。PC だけ
  'sheet_prepare_tabs', 'sheet_self_check', 'sheet_triggers_install', 'sheet_triggers_remove', 'sheet_sync_resume', 'sheet_id_set',
  // 第2段階（2026-12-03）：アプリが画面に出すものをまとめて1回で読む。PC だけ・読むだけ
  'sheet_app_view',
];
/** アプリ（本体）との取り決めの版。sheet_app_view・expect_name を足したときに 2（本体は sheet_api が 2 未満なら古いと見る） */
const SHEET_API_VERSION = 2;
/** sheet_app_view の予定の期間の初期値（今日の何日前〜何日先） */
const SHEET_VIEW_PAST_DAYS = 7;
const SHEET_VIEW_FUTURE_DAYS = 62;
/** スマホ（PHONE）に許す口：見る・思考メモを足す・振り分ける・完了を押す（保留に記録するだけ）。
 *  やった時間を足す・完了の確定（保留の取り消し）・上限の変更・取り込みと照合は PC だけ */
const SHEET_PHONE_ACTIONS = ['sheet_today', 'sheet_tasks', 'sheet_events', 'memo_list', 'memo_add', 'memo_route', 'task_complete'];
/** スマホの完了（保留）の一覧の上限（スクリプト プロパティの1つの値 9KB に収まる数。1件 約150バイト × 40） */
const SHEET_PENDING_MAX = 40;
const SHEET_PENDING_NAME_MAX = 30;

/** その役に許すシートの口 */
function sheetActionsFor_(role) {
  if (role === 'PC') return SHEET_ACTION_NAMES;
  if (role === 'PHONE') return SHEET_PHONE_ACTIONS;
  return [];
}

/** 受け取る文字の長さの上限 */
const SHEET_TEXT_LIMITS = { memo: 2000, name: 200, category: 50, step: 200, place: 200, note: 500 };
const SHEET_EVENTS_MAX_DAYS = 400;    // sheet_events の期間の上限
const SHEET_MINUTES_MAX = 10000;      // 目安・実際の分数の上限
const SHEET_ADD_MINUTES_MAX = 600;    // 1回に足せるやった時間の上限

/** シートの口なら実行して返事を返す。シートの口でなければ null（gas_bridge.gs の runAction_ が呼ぶ）。
 *  all：dispatch_ がまとめて読んだスクリプト プロパティ（sheet_app_view は読み直さない） */
function runSheetAction_(action, body, role, all) {
  if (SHEET_ACTION_NAMES.indexOf(action) < 0) return null;
  const ctx = { role: role, action: action };
  switch (action) {
    case 'sheet_today': return withSheetRead_(function () { return sheetToday_(); });
    case 'sheet_app_view': return sheetAppView_(body, all || PropertiesService.getScriptProperties().getProperties() || {});
    case 'sheet_tasks': return withSheetRead_(function () { return sheetTasks_(body); });
    case 'sheet_events': return withSheetRead_(function () { return sheetEvents_(body); });
    case 'memo_list': return withSheetRead_(function () { return memoList_(null); });
    case 'task_pending_list': return withSheetRead_(function () { return pendingList_(); });
    case 'memo_add': return withSheetWrite_(ctx, body, function () { return memoAdd_(body); });
    case 'memo_route': return withSheetWrite_(ctx, body, function () { return memoRoute_(body); });
    case 'task_complete': return withSheetWrite_(ctx, body, function (c) {
      return c.role === 'PC' ? taskComplete_(body) : taskMarkPending_(body);
    });
    case 'task_add_minutes': return withSheetWrite_(ctx, body, function () { return taskAddMinutes_(body); });
    case 'task_pending_clear': return withSheetWrite_(ctx, body, function () { return pendingClear_(body); });
    case 'sheet_cap_set': return withSheetWrite_(ctx, body, function () { return capSet_(body); });
    case 'sheet_import_preview': return withSheetWrite_(ctx, body, function () { return importPreview_(); });
    case 'sheet_import_confirm': return withSheetWrite_(ctx, body, function () { return importConfirm_(); });
    case 'sheet_match_preview': return withSheetWrite_(ctx, body, function () { return matchPreview_(); });
    case 'sheet_match_confirm': return withSheetWrite_(ctx, body, function () { return matchConfirm_(); });
    case 'sheet_self_check': return withSheetRead_(function () { return selfCheck_(); });
    case 'sheet_prepare_tabs': return withSheetWrite_(ctx, body, function () { return prepareTabs_(); });
    case 'sheet_triggers_install': return withSheetWrite_(ctx, body, function () { return webInstallTriggers_(); });
    case 'sheet_triggers_remove': return withSheetWrite_(ctx, body, function () { return { ok: true, removed: removeSyncTriggers_() }; });
    case 'sheet_sync_resume': return withSheetWrite_(ctx, body, function () { return syncResume_(); });
    case 'sheet_id_set': return withSheetWrite_(ctx, body, function () { return sheetIdSet_(body); });
  }
  return null;
}

/* ===== 読むだけの口 ===== */

/** 今日の内容：予定（今日）・今日やること（1段目）・今週締切（2段目）・3段目、ショートカット用の文字 */
function sheetToday_() {
  const book = openBook_();
  const today = todayJst_();
  const cap = dailyCap_();
  const pending = pendingIds_();
  const tasks = readTable_(book, SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
  const tiers = { 1: [], 2: [], 3: [] };
  tasks.rows.forEach(function (row) {
    const t = taskFromRow_(rowObject_(tasks, row, SHEET_HEADERS.TASKS));
    if (!t.name) return;
    const k = tierOf_(t, today, cap);
    if (k.tier === 0) return;
    tiers[k.tier].push(taskOut_(t, k, pending));
  });
  [1, 2, 3].forEach(function (n) { tiers[n].sort(compareTasks_); });
  const events = eventsBetween_(book, today, today);
  return {
    ok: true, date: today, cap_min: cap, events: events,
    tier1: tiers[1], tier2: tiers[2], tier3: tiers[3],
    text: todayText_(today, events, tiers[1], tiers[2]),
  };
}

function taskOut_(t, k, pending) {
  return {
    id: t.id, name: t.name, category: t.category, status: t.status,
    due: t.due, due_time: t.due_time, do_date: t.do_date,
    estimate: t.estimate, done_min: t.done_min, next_step: t.next_step,
    tier: k.tier, reasons: k.reasons,
    per_day: k.per_day === null ? null : Math.round(k.per_day * 10) / 10,
    today_min: k.today_min,
    pending_done: pending.indexOf(idKey_(t.id)) >= 0,
  };
}

/* ===== アプリ（PC）がまとめて読む口（第2段階：2026-12-03） ===== */

/** アプリの画面に出すものを1回で返す（読むだけ。ロックは取らない）。
 *  入力：from・to（予定の期間。省略時は今日の SHEET_VIEW_PAST_DAYS 日前〜 SHEET_VIEW_FUTURE_DAYS 日先）。
 *  出力：ok・version・sheet_api・date（東京の今日）・cap_min・tasks（完了でない全行。段・理由・今日の分・カレンダーID・同じ ID の印）・
 *        events（予定タブ。カレンダーID つき）・pending（スマホで完了にした保留）・memo_new（思考メモの未振り分けの件数）。
 *  プロパティは all（dispatch_ が読んだもの）だけを使い、読み直さない（1回あたりのプロパティの読み取りは dispatch_ の1回だけ）。
 *  失敗は { ok:false, error, code }：code は not_set（SHEET_ID が無い）・open（シートが開けない）・sheet（タブ・見出しなど） */
function sheetAppView_(body, all) {
  const today = todayJst_();
  const from = normDate_(body && body.from) || addDays_(today, -SHEET_VIEW_PAST_DAYS);
  const to = normDate_(body && body.to) || addDays_(today, SHEET_VIEW_FUTURE_DAYS);
  const base = { version: SCRIPT_VERSION, sheet_api: SHEET_API_VERSION, date: today };
  if (to < from || diffDays_(from, to) > SHEET_EVENTS_MAX_DAYS) return Object.assign({ ok: false, error: 'bad range', code: 'sheet' }, base);
  if (!all[SHEET_ID_PROP]) return Object.assign({ ok: false, error: SHEET_NOT_SET_ERROR, code: 'not_set' }, base);
  let book;
  try {
    book = openBook_(all);
  } catch (err) {
    return Object.assign({ ok: false, error: sheetError_(err), code: 'open' }, base);
  }
  try {
    const cap = normCap_(all[SHEET_CAP_PROP]);
    let pendingRaw = [];
    try { pendingRaw = JSON.parse(all[SHEET_PENDING_PROP] || '[]') || []; } catch (err) { pendingRaw = []; }
    const pendingKeys = pendingRaw.map(function (x) { return idKey_(x && x.id); });
    const table = readTable_(book, SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
    const count = {};
    const rows = table.rows.map(function (row) {
      const o = rowObject_(table, row, SHEET_HEADERS.TASKS);
      const key = idKey_(o['ID']);
      if (key) count[key] = (count[key] || 0) + 1;
      return o;
    });
    const tasks = [];
    rows.forEach(function (o) {
      const t = taskFromRow_(o);
      if (!t.name) return;
      const k = tierOf_(t, today, cap);
      if (k.tier === 0) return;
      const out = taskOut_(t, k, pendingKeys);
      out.id = idKey_(t.id);
      out.cal_id = cellText_(o['カレンダーID']);
      out.dup = !!out.id && count[out.id] > 1;
      tasks.push(out);
    });
    tasks.sort(function (a, b) { return a.tier !== b.tier ? a.tier - b.tier : compareTasks_(a, b); });
    let events = [];
    let eventsError = '';
    try {
      events = eventsBetween_(book, from, to);
    } catch (err) {
      eventsError = sheetError_(err);   // 予定タブが無い・見出しが違う：やることは出す
    }
    let memoNew = null;
    try { memoNew = memoList_(book).rows.length; } catch (err) { memoNew = null; }
    const exists = {};
    rows.forEach(function (o) { const key = idKey_(o['ID']); if (key) exists[key] = true; });
    const pending = pendingRaw.filter(function (x) { return x && x.id; }).map(function (x) {
      return { id: idKey_(x.id), name: cellText_(x.name), at: cellText_(x.at), exists: !!exists[idKey_(x.id)] };
    });
    return Object.assign({
      ok: true, cap_min: cap, from: from, to: to, tasks: tasks, events: events, events_error: eventsError,
      pending: pending, memo_new: memoNew,
    }, base);
  } catch (err) {
    return Object.assign({ ok: false, error: sheetError_(err), code: 'sheet' }, base);
  }
}

/** やることの全行（見出しの名前をキーにした形）。include_done なら「完了・やめたもの」も */
function sheetTasks_(body) {
  const book = openBook_();
  const today = todayJst_();
  const cap = dailyCap_();
  const tasks = readTable_(book, SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
  const rows = tasks.rows.map(function (row) {
    const o = allColumns_(tasks, row);
    o.tier = tierOf_(taskFromRow_(rowObject_(tasks, row, SHEET_HEADERS.TASKS)), today, cap).tier;
    return o;
  });
  const out = { ok: true, date: today, cap_min: cap, rows: rows };
  if (body && body.include_done) {
    const done = readTable_(book, SHEET_TABS.DONE, SHEET_HEADERS.DONE);
    out.done_rows = done.rows.map(function (row) { return allColumns_(done, row); });
  }
  return out;
}

/** 1行の全部の列（1行目の見出しの文字をそのままキーにする） */
function allColumns_(table, row) {
  const o = {};
  table.header.forEach(function (h, i) {
    const k = cellText_(h);
    if (k && !(k in o)) o[k] = row.d[i];
  });
  return o;
}

/** 予定を期間で返す（from・to：'yyyy-MM-dd'。省略時は今日から30日） */
function sheetEvents_(body) {
  const today = todayJst_();
  const from = normDate_(body && body.from) || today;
  const to = normDate_(body && body.to) || addDays_(from, 30);
  if (to < from) return { ok: false, error: 'to is before from' };
  if (diffDays_(from, to) > SHEET_EVENTS_MAX_DAYS) return { ok: false, error: 'range too long' };
  return { ok: true, from: from, to: to, rows: eventsBetween_(openBook_(), from, to) };
}

/** 予定タブの行のうち、日付が from〜to のもの（日付・開始の順） */
function eventsBetween_(book, from, to) {
  const table = readTable_(book, SHEET_TABS.EVENTS, SHEET_HEADERS.EVENTS);
  const out = [];
  table.rows.forEach(function (row) {
    const o = rowObject_(table, row, SHEET_HEADERS.EVENTS);
    const date = normDate_(o['日付']);
    if (!date || date < from || date > to) return;
    out.push({
      id: cellText_(o['ID']), date: date, start: normTime_(o['開始']), end: normTime_(o['終了']),
      category: cellText_(o['区分']), title: eventTitle_(o['区分'], o['予定']), name: cellText_(o['予定']),
      place: cellText_(o['場所']), memo: cellText_(o['メモ']), status: cellText_(o['状態']),
      cal_id: cellText_(o['カレンダーID']),
    });
  });
  out.sort(function (a, b) {
    if (a.date !== b.date) return a.date < b.date ? -1 : 1;
    return (a.start || '') < (b.start || '') ? -1 : ((a.start || '') > (b.start || '') ? 1 : 0);
  });
  return out;
}

/** 思考メモの未振り分け（古い順） */
function memoList_(book) {
  const table = readTable_(book || openBook_(), SHEET_TABS.MEMO, SHEET_HEADERS.MEMO);
  const out = [];
  table.rows.forEach(function (row) {
    const o = rowObject_(table, row, SHEET_HEADERS.MEMO);
    const status = cellText_(o['状態']);
    if (status !== '' && status !== MEMO_STATUS.NEW) return;
    if (!cellText_(o['メモ']) || !cellText_(o['ID'])) return;
    out.push({ id: cellText_(o['ID']), written: cellText_(o['書いた日時']), text: cellText_(o['メモ']) });
  });
  out.sort(function (a, b) {
    if (a.written !== b.written) return a.written < b.written ? -1 : 1;
    return (idNumber_(a.id, SHEET_ID_PREFIX.MEMO) || 0) - (idNumber_(b.id, SHEET_ID_PREFIX.MEMO) || 0);
  });
  return { ok: true, rows: out };
}

/* ===== 思考メモ ===== */

/** 思考メモを1件足す（text） */
function memoAdd_(body) {
  const text = cellText_(body.text).slice(0, SHEET_TEXT_LIMITS.memo);
  if (!text) return { ok: false, error: 'text required' };
  const table = readTable_(openBook_(), SHEET_TABS.MEMO, SHEET_HEADERS.MEMO);
  const id = nextId_(SHEET_ID_PREFIX.MEMO, idsOf_(table));
  appendRows_(table, [{ 'ID': id, '書いた日時': nowJst_(), 'メモ': text, '状態': MEMO_STATUS.NEW }]);
  return { ok: true, id: id };
}

/** 思考メモを振り分ける（id、to：task・event・keep・drop）。
 *  task：name（必須）・category・due・due_time・estimate・next_step・do_date → やることに行を足す
 *  event：title（必須）・date（必須）・start・end・category・place・memo → 予定に行を足す
 *  どちらも、メモの行に状態・振り分けた日時・行き先ID を書く */
function memoRoute_(body) {
  const to = cellText_(body.to);
  const status = { task: MEMO_STATUS.TASK, event: MEMO_STATUS.EVENT, keep: MEMO_STATUS.KEEP, drop: MEMO_STATUS.DROP }[to];
  if (!status) return { ok: false, error: 'to must be task, event, keep or drop' };
  const book = openBook_();
  const memos = readTable_(book, SHEET_TABS.MEMO, SHEET_HEADERS.MEMO);
  const found = findUniqueRow_(memos, body.id, 'memo not found');
  if (found.error) return { ok: false, error: found.error };
  const memoRow = found.row;
  const memoId = idKey_(memoRow.d[colOf_(memos.map, 'ID')]);
  const nowStatus = cellText_(memoRow.d[colOf_(memos.map, '状態')]);
  if (nowStatus !== '' && nowStatus !== MEMO_STATUS.NEW) return { ok: false, error: 'memo already routed' };
  let dest = '';
  if (to === 'task') {
    const made = buildTaskRow_(body, memoId);
    if (made.error) return { ok: false, error: made.error };
    const tasks = readTable_(book, SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
    const done = readTable_(book, SHEET_TABS.DONE, SHEET_HEADERS.DONE);
    dest = nextId_(SHEET_ID_PREFIX.TASK, idsOf_(tasks).concat(idsOf_(done)));
    made.row['ID'] = dest;
    appendRows_(tasks, [made.row]);
  } else if (to === 'event') {
    const made = buildEventRow_(body, memoId);
    if (made.error) return { ok: false, error: made.error };
    const events = readTable_(book, SHEET_TABS.EVENTS, SHEET_HEADERS.EVENTS);
    dest = nextId_(SHEET_ID_PREFIX.EVENT, idsOf_(events));
    made.row['ID'] = dest;
    appendRows_(events, [made.row]);
  }
  writeRowById_(memos, memoId, { '状態': status, '振り分けた日時': nowJst_(), '行き先ID': dest });
  return { ok: true, id: memoId, status: status, dest_id: dest };
}

/** 振り分けで足すやることの行（ID は呼び出し側で入れる） */
function buildTaskRow_(body, memoId) {
  const name = oneLine_(body.name, SHEET_TEXT_LIMITS.name);
  if (!name) return { error: 'name required' };
  const due = normDate_(body.due);
  if (cellText_(body.due) && !due) return { error: 'due must be yyyy-mm-dd' };
  const time = normTime_(body.due_time);
  if (cellText_(body.due_time) && !time) return { error: 'due_time must be hh:mm' };
  if (time && !due) return { error: 'due_time needs due' };
  const doDate = normDate_(body.do_date);
  if (cellText_(body.do_date) && !doDate) return { error: 'do_date must be yyyy-mm-dd' };
  const est = parseMinutes_(body.estimate);
  if (cellText_(body.estimate) && (est === null || est < 0 || est > SHEET_MINUTES_MAX)) return { error: 'bad estimate' };
  return {
    row: {
      '状態': '未着手', '区分': oneLine_(body.category, SHEET_TEXT_LIMITS.category), 'やること': name,
      '締切・日時': deadlineLabel_(due, time), '次にやる一歩': oneLine_(body.next_step, SHEET_TEXT_LIMITS.step),
      '目安(分)': est === null ? '' : est, '出どころ': '思考メモ ' + memoId,
      '締切日': due, '締切時刻': time, 'やる日': doDate,
    },
  };
}

/** 振り分けで足す予定の行（ID は呼び出し側で入れる） */
function buildEventRow_(body, memoId) {
  const title = oneLine_(body.title, SHEET_TEXT_LIMITS.name);
  if (!title) return { error: 'title required' };
  const date = normDate_(body.date);
  if (!date) return { error: 'date must be yyyy-mm-dd' };
  const start = normTime_(body.start), end = normTime_(body.end);
  if ((cellText_(body.start) && !start) || (cellText_(body.end) && !end)) return { error: 'start/end must be hh:mm' };
  if (end && !start) return { error: 'end needs start' };
  if (start && end && end < start) return { error: 'end is before start' };
  const note = oneLine_(body.memo, SHEET_TEXT_LIMITS.note);
  return {
    row: {
      '日付': date, '開始': start, '終了': end, '区分': oneLine_(body.category, SHEET_TEXT_LIMITS.category),
      '予定': title, '場所': oneLine_(body.place, SHEET_TEXT_LIMITS.place),
      'メモ': (note ? note + ' ' : '') + '（思考メモ ' + memoId + ' から）',
    },
  };
}

/* ===== やることの完了・時間 ===== */

/** PC の完了：「完了・やめたもの」に行を写し、写せたことを確かめてから「やること」の行を消す。
 *  実際(分)は minutes（無ければやった時間(分)）。カレンダーの予定があれば題名の頭に【完了 m/d】。
 *  途中で止まっても、もう一度呼べば続きから同じ結果になる（すでに完了のタブにあれば写さない） */
function taskComplete_(body) {
  const id = idKey_(body.id);
  if (!id) return { ok: false, error: 'id required' };
  const minutes = parseMinutes_(body.minutes);
  if (cellText_(body.minutes) && (minutes === null || minutes < 0 || minutes > SHEET_MINUTES_MAX)) {
    return { ok: false, error: 'bad minutes' };
  }
  const book = openBook_();
  const today = todayJst_();
  const tasks = readTable_(book, SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
  const done = readTable_(book, SHEET_TABS.DONE, SHEET_HEADERS.DONE);
  const rows = findRows_(tasks, id);
  if (!rows.length) {
    removePending_(id);
    return findRow_(done, id) ? { ok: true, id: id, already: true } : { ok: false, error: 'task not found' };
  }
  // 同じ ID が2行あるときは断る（どちらの行か決められない。写しが次の回に下の行の番号を振り直す）
  if (rows.length > 1) return { ok: false, error: 'duplicate id: ' + id + '（写しが次の回に下の行の番号を振り直します）' };
  const o = rowObject_(tasks, rows[0], SHEET_HEADERS.TASKS);
  const name = cellText_(o['やること']);
  if (!nameMatches_(body, name)) return { ok: false, error: 'name mismatch', id: id, name: name };
  const inDone = findRows_(done, id);
  // 完了タブに同じ ID があるとき：同じ名前なら前回の途中で止まったもの（写さずに元の行を消して終える）。違う名前なら断る
  if (inDone.length && !inDone.some(function (r) { return cellText_(rowObject_(done, r, ['やること'])['やること']) === name; })) {
    return { ok: false, error: 'id already used in the done tab: ' + id + '（ID を直してください）' };
  }
  const actual = minutes !== null ? minutes : parseMinutes_(o['やった時間(分)']);
  if (!inDone.length) {
    appendRows_(done, [{
      '終わった日': today, '区分': cellText_(o['区分']), 'やること': name, '結果': TASK_DONE_STATUS,
      '目安(分)': parseMinutes_(o['目安(分)']) === null ? '' : parseMinutes_(o['目安(分)']),
      '実際(分)': actual === null ? '' : actual,
      '振り返り': body.review ? oneLine_(body.review, SHEET_TEXT_LIMITS.note) : cellText_(o['振り返り']),
      'ID': id, '締切日': normDate_(o['締切日']),
    }]);
    SpreadsheetApp.flush();
    if (!findRow_(rereadTable_(done), id)) return { ok: false, error: 'could not copy the row' };
  }
  // 消す直前に ID を読み直して確かめる（人の並べ替えで行番号が変わっても、この行だけを消す）
  deleteRowById_(tasks, id);
  removePending_(id);
  const calId = cellText_(o['カレンダーID']);
  const calendar = calId ? markDoneOnCalendar_(calId, normDate_(o['締切日']), today) : 'none';
  return { ok: true, id: id, actual_min: actual, calendar: calendar };
}

/** スマホの完了：保留に記録するだけ（やることは消さない・状態も変えない） */
function taskMarkPending_(body) {
  const id = idKey_(body.id);
  if (!id) return { ok: false, error: 'id required' };
  const tasks = readTable_(openBook_(), SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
  const found = findUniqueRow_(tasks, id, 'task not found');
  if (found.error) return { ok: false, error: found.error };
  const list = readJsonProp_(SHEET_PENDING_PROP, []);
  if (!list.some(function (x) { return x.id === id; })) {
    if (list.length >= SHEET_PENDING_MAX) return { ok: false, error: 'too many pending' };
    list.push({ id: id, name: cellText_(found.row.d[colOf_(tasks.map, 'やること')]).slice(0, SHEET_PENDING_NAME_MAX), at: nowJst_() });
    if (!writeJsonProp_(SHEET_PENDING_PROP, list)) return { ok: false, error: 'too many pending' };
  }
  return { ok: true, id: id, pending: true };
}

/** スマホで完了を押した（保留の）やることの一覧（PC が読む）。exists：まだ「やること」にあるか */
function pendingList_() {
  const list = readJsonProp_(SHEET_PENDING_PROP, []);
  let tasks = null;
  try { tasks = readTable_(openBook_(), SHEET_TABS.TASKS, SHEET_HEADERS.TASKS); } catch (err) { tasks = null; }
  return {
    ok: true,
    items: list.map(function (x) {
      return { id: x.id, name: x.name, at: x.at, exists: tasks ? !!findRow_(tasks, x.id) : null };
    }),
  };
}

/** 保留を取り消す（PC で「まだ終わっていない」と決めたとき） */
function pendingClear_(body) {
  const id = idKey_(body.id);
  if (!id) return { ok: false, error: 'id required' };
  return { ok: true, id: id, removed: removePending_(id) };
}

function pendingIds_() {
  return readJsonProp_(SHEET_PENDING_PROP, []).map(function (x) { return idKey_(x.id); });
}

function removePending_(id) {
  const list = readJsonProp_(SHEET_PENDING_PROP, []);
  const rest = list.filter(function (x) { return x.id !== id; });
  if (rest.length !== list.length) writeJsonProp_(SHEET_PENDING_PROP, rest);
  return rest.length !== list.length;
}

/** expect_name（なくてもよい）が今の行の名前と同じか。無ければ true（古い呼び方の動きは変えない）。
 *  ID の使い回し・名前の変更のときに、別のやることへ書かないため（第2段階：2026-12-03） */
function nameMatches_(body, name) {
  const want = cellText_(body && body.expect_name);
  if (!want) return true;
  return oneLine_(want, SHEET_TEXT_LIMITS.name) === oneLine_(name, SHEET_TEXT_LIMITS.name);
}

/** やった時間(分)に minutes を足す（PC だけ）。expect_name があれば名前が同じときだけ */
function taskAddMinutes_(body) {
  const id = idKey_(body.id);
  const add = parseMinutes_(body.minutes);
  if (!id) return { ok: false, error: 'id required' };
  if (add === null || add <= 0 || add > SHEET_ADD_MINUTES_MAX || Math.round(add) !== add) {
    return { ok: false, error: 'minutes must be 1-' + SHEET_ADD_MINUTES_MAX };
  }
  const tasks = readTable_(openBook_(), SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
  const found = findUniqueRow_(tasks, id, 'task not found');
  if (found.error) return { ok: false, error: found.error };
  const name = cellText_(found.row.d[colOf_(tasks.map, 'やること')]);
  if (!nameMatches_(body, name)) return { ok: false, error: 'name mismatch', id: id, name: name };
  const now = parseMinutes_(rowObject_(tasks, found.row, ['やった時間(分)'])['やった時間(分)']) || 0;
  const total = now + add;
  writeRowById_(tasks, id, { 'やった時間(分)': total });
  return { ok: true, id: id, done_min: total };
}

/** 1日あたりの必要時間の上限（分）を変える（PC だけ）。第1段階では表示に使うだけ（アプリの制限には関わらない） */
function capSet_(body) {
  const n = parseMinutes_(body.minutes);
  if (n === null || Math.round(n) !== n || n < SHEET_DAILY_CAP_MIN || n > SHEET_DAILY_CAP_MAX) {
    return { ok: false, error: 'minutes must be ' + SHEET_DAILY_CAP_MIN + '-' + SHEET_DAILY_CAP_MAX };
  }
  PropertiesService.getScriptProperties().setProperty(SHEET_CAP_PROP, String(n));
  return { ok: true, cap_min: n };
}
