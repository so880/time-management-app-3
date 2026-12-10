/**
 * スプレッドシート連携（第1段階）：シート → メインのカレンダーへの写し（2026-11-30）
 *
 * 向きはシート → カレンダーの一方向だけ。15分ごとの時間主導のトリガー（sheetSyncTrigger）が行う。
 *  - 「予定」タブでカレンダーIDが空の行（今日以降）→ 予定を作り、カレンダーIDを書き戻す（開始があれば時刻つき）
 *  - 「やること」タブで締切日があり（今日以降）カレンダーIDが空の行 → 締切の予定を作り、前日 20:00 に通知を出し、書き戻す。
 *    締切の予定は**すべて終日**（締切時刻は題名の最後に（hh:mm）で書く）。時刻つきにすると、長さ0分でも、題名に
 *    「テスト」「インターン」などを含む予定がアプリのカメラの強制オフ（presence_api.camera_off_windows）に入り、
 *    その時間の勉強が数えられなくなるため（2026-11-30 統括の決定）。終日の予定は特例（gate）にも強制オフにも入らない
 *  - やることを PC で完了にしたら、その予定の題名の頭に【完了 m/d】を付ける（自分が作った・繰り返しでない予定だけ。
 *    失敗したら次の写しで3回までやり直し、それでもだめなら諦めて結果に出す）
 * 印：写しが作った予定にだけ、タグ fcsheet＝行の ID と fcsheet_src＝sync を付ける（作った直後、通知の設定より先に）。
 *  写しが探すのは、この2つがそろった予定だけ（照合でつないだ既存の予定・ほかの印の予定は使わない）。
 *  list_events の返事の sheetId はこの印（写しが作った予定のときだけ行の ID。第2段階でアプリが二重の表示を除く）。
 * 二重に作らない・増え続けない：
 *  - 作る前にその日の予定から自分の印を探す・1件作るごとにすぐ書き戻す（書く直前に行の ID を確かめる）・ロックの中で行う
 *  - 作った後の失敗（印・通知）では作った予定を消す。失敗が1つでも出たら止め具（SHEET_SYNC_HALT）をかけ、次の回から作らない。
 *    外すのは持ち主がエディタで sheetSyncResume を実行したとき、または PC の口 sheet_sync_resume（2026-12-03）
 *  - 1回に作るのは SHEET_SYNC_MAX_PER_RUN 件まで、1日に SHEET_SYNC_MAX_PER_DAY 件まで（届いたら止め具をかける）
 * 既存の予定と二重にならないように、予定の写しは取り込みの確定のあと、締切の写しは照合の確定のあとにだけ動く
 * （スクリプト プロパティ SHEET_EVENT_CAL_ON・SHEET_TASK_CAL_ON に確定したときの SHEET_ID）。
 * シートの日時・題名を後から変えても、作った予定は直さない（第1段階。直すかは依頼者が決める）。
 */

const SHEET_TAG_KEY = 'fcsheet';
const SHEET_TAG_SRC_KEY = 'fcsheet_src';
const SHEET_TAG_SRC = 'sync';
const SHEET_SYNC_MAX_PER_RUN = 30;     // 1回の写しで作る予定の数の上限（1回の実行を短く保つ）
const SHEET_SYNC_MAX_PER_DAY = 200;    // 1日に作る予定の数の上限（暴走の歯止め。初回の締切は約40件）
const SHEET_SYNC_EVERY_MIN = 15;       // トリガーの間隔（公式に選べるのは 1・5・10・15・30 分）
const SHEET_SYNC_HANDLER = 'sheetSyncTrigger';
const SHEET_SYNC_HALT_PROP = 'SHEET_SYNC_HALT';     // 止め具（{at, why}）。あれば写しは何も作らない
const SHEET_SYNC_COUNT_PROP = 'SHEET_SYNC_COUNT';   // その日に作った数（{date, n}）
const SHEET_RETRY_MAX = 50;            // 【完了】のやり直しの一覧の件数の上限
const SHEET_RETRY_TRIES = 3;           // 1件をやり直す回数の上限

/** 時間主導のトリガーから呼ばれる（エディタで選んで実行しても同じ）。引数・戻り値でデータを渡さない */
function sheetSyncTrigger(e) {
  if (!requireOwner_(e)) return;
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) return;   // ほかの書き込みの途中なら、この回は休む（次の回にやる）
  try {
    const r = syncSheetToCalendar_(false);
    console.log('sheet sync: ' + JSON.stringify(syncSummary_(r)));
  } catch (err) {
    console.error('sheet sync failed: ' + sheetError_(err));
  } finally {
    lock.releaseLock();
  }
}

/** 止め具を外す（写しを再開する）。原因を直してから実行する */
function sheetSyncResume() {
  if (!requireOwner_()) return;
  const r = syncResume_();
  Logger.log(r.was_halted ? '止め具を外しました（止めた理由：' + r.why + '）' : '止め具はかかっていませんでした');
}

/** 止め具を外す（エディタの sheetSyncResume と、PC の口 sheet_sync_resume の両方が使う） */
function syncResume_() {
  const halt = readJsonProp_(SHEET_SYNC_HALT_PROP, null);
  PropertiesService.getScriptProperties().deleteProperty(SHEET_SYNC_HALT_PROP);
  return { ok: true, was_halted: !!halt, why: halt ? String(halt.why || '') : '' };
}

/** 15分ごとの写しのトリガーを作る（同じ関数のトリガーがあれば消してから1つだけ作る） */
function sheetInstallTriggers() {
  if (!requireOwner_()) return;
  const r = installSyncTriggers_();
  Logger.log(r.ok ? 'トリガーを作りました：' + SHEET_SYNC_HANDLER + '（' + SHEET_SYNC_EVERY_MIN + '分ごと）'
    : 'トリガーを作れませんでした：' + r.error);
}

/** 写しのトリガーを消す（うまくいかないときに写しを止める） */
function sheetRemoveTriggers() {
  if (!requireOwner_()) return;
  Logger.log('トリガーを ' + removeSyncTriggers_() + ' 件消しました');
}

/** 写しのトリガーを1つだけにする：同じ関数のトリガーを全部消してから1つ作り、作ったあとに1つだけあるかを確かめる。
 *  トリガーは作った人のアカウントで動き（公式：Installable triggers always run under the account of the person who created them）、
 *  getProjectTriggers は「このプロジェクトの、いまの利用者の」トリガーだけを返す（公式の ScriptApp の説明）。
 *  なので、作ったあとに getProjectTriggers で見えることが「いまの実行者のトリガー」であることの確かめになる */
function installSyncTriggers_() {
  const removed = removeSyncTriggers_();
  ScriptApp.newTrigger(SHEET_SYNC_HANDLER).timeBased().everyMinutes(SHEET_SYNC_EVERY_MIN).create();
  const n = syncTriggerCount_();
  if (n !== 1) return { ok: false, error: '作ったあとのトリガーの数が ' + n + ' 件です', removed: removed, triggers: n };
  return { ok: true, removed: removed, triggers: n, every_min: SHEET_SYNC_EVERY_MIN };
}

/** PC の口（sheet_triggers_install）から作るとき：ウェブアプリは「自分として実行」（公式：the script always executes as you,
 *  the owner of the script）なので、実行しているアカウントがこのプロジェクトの持ち主であることを確かめてから作る
 *  （持ち主でない・確かめられないときは作らない。エディタで sheetInstallTriggers を実行してもらう） */
const WEB_TRIGGER_FALLBACK = 'Apps Script のエディタで sheetInstallTriggers を選んで「実行」してください（docs/SHEET_SETUP.md 手順48）';

function webInstallTriggers_() {
  if (!effectiveIsScriptOwner_()) {
    return { ok: false, error: 'PC からはトリガーを作れませんでした（持ち主として動いていることを確かめられません）。' + WEB_TRIGGER_FALLBACK };
  }
  let r;
  try {
    r = installSyncTriggers_();
  } catch (err) {
    // ウェブアプリの実行から作れない等。理由は短く（中身・値は入らない）
    return { ok: false, error: 'PC からはトリガーを作れませんでした（' + sheetError_(err).slice(0, 80) + '）。' + WEB_TRIGGER_FALLBACK };
  }
  if (!r.ok) r.error = 'PC からはトリガーを作れませんでした（' + r.error + '）。' + WEB_TRIGGER_FALLBACK;
  return r;
}

/** いまの実行者（getEffectiveUser）が、このスクリプトのファイルの持ち主か。確かめられなければ false */
function effectiveIsScriptOwner_() {
  try {
    const me = Session.getEffectiveUser().getEmail();
    const owner = DriveApp.getFileById(ScriptApp.getScriptId()).getOwner();
    return !!me && !!owner && owner.getEmail() === me;
  } catch (err) {
    return false;
  }
}

/** 写しのトリガーの数（このプロジェクト・いまの利用者の分） */
function syncTriggerCount_() {
  return ScriptApp.getProjectTriggers().filter(function (t) { return t.getHandlerFunction() === SHEET_SYNC_HANDLER; }).length;
}

function removeSyncTriggers_() {
  let n = 0;
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === SHEET_SYNC_HANDLER) { ScriptApp.deleteTrigger(t); n++; }
  });
  return n;
}

/** 実行ログに出す要約（件数と ID だけ。題名は出さない） */
function syncSummary_(r) {
  return {
    halted: r.halted, ids_added: r.ids_added, ids_renumbered: r.ids_renumbered, created: r.created, failed: r.failed,
    left: r.left, moved: r.moved, marks_retried: r.marks_retried, marks_gave_up: r.marks_gave_up,
  };
}

/** 止め具をかける */
function haltSync_(why) {
  writeJsonProp_(SHEET_SYNC_HALT_PROP, { at: nowJst_(), why: String(why).slice(0, 200) });
}

/** 写しの本体（ロックは呼び出し側）。dryRun なら何も作らず・書かず、作る予定の一覧（plan）だけを返す。
 *  dryRun では SHEET_*_CAL_ON が無くても、オンにしたときに作る予定を一覧にする */
function syncSheetToCalendar_(dryRun) {
  const eventsOn = calSyncOn_(SHEET_EVENT_CAL_PROP);
  const tasksOn = calSyncOn_(SHEET_TASK_CAL_PROP);
  const out = { halted: false, ids_added: 0, ids_renumbered: 0, created: 0, failed: 0, left: 0, moved: 0,
    marks_retried: 0, marks_gave_up: 0, plan: [], events_on: eventsOn, tasks_on: tasksOn };
  if (!dryRun && readJsonProp_(SHEET_SYNC_HALT_PROP, null)) {
    out.halted = true;
    return out;
  }
  const book = openBook_();
  const today = todayJst_();
  const fixed = fixIds_(book, dryRun);
  out.ids_added = fixed.added;
  out.ids_renumbered = fixed.renumbered;

  const plan = [];
  const events = readTable_(book, SHEET_TABS.EVENTS, SHEET_HEADERS.EVENTS);
  if (eventsOn || dryRun) {
    events.rows.forEach(function (row) {
      const o = rowObject_(events, row, SHEET_HEADERS.EVENTS);
      const date = normDate_(o['日付']);
      if (!cellText_(o['ID']) || cellText_(o['カレンダーID']) || !date || date < today || !cellText_(o['予定'])) return;
      const start = normTime_(o['開始']);
      const endRaw = normTime_(o['終了']);
      plan.push({
        kind: 'event', table: events, id: idKey_(o['ID']), date: date,
        start: start, end: start ? (endRaw && endRaw > start ? endRaw : start) : '',
        title: eventTitle_(o['区分'], o['予定']), place: cellText_(o['場所']), memo: cellText_(o['メモ']),
      });
    });
  }
  const tasks = readTable_(book, SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
  if (tasksOn || dryRun) {
    tasks.rows.forEach(function (row) {
      const o = rowObject_(tasks, row, SHEET_HEADERS.TASKS);
      const t = taskFromRow_(o);
      if (!t.id || !t.name || t.status === TASK_DONE_STATUS || !t.due || t.due < today || cellText_(o['カレンダーID'])) return;
      plan.push({
        kind: 'deadline', table: tasks, id: idKey_(t.id), date: t.due, start: '', end: '',
        title: deadlineTitle_(t.category, t.name, t.due_time), place: '', memo: '',
      });
    });
  }
  out.plan = plan.map(function (p) {
    return { kind: p.kind, id: p.id, date: p.date, start: p.start, end: p.end, allday: !p.start,
      remind_min: p.kind === 'deadline' ? remindMinutes_(DEADLINE_REMIND_HM) : null };
  });
  if (dryRun) return out;

  const cal = CalendarApp.getDefaultCalendar();
  const count = readJsonProp_(SHEET_SYNC_COUNT_PROP, null);
  let madeToday = count && count.date === today ? Number(count.n) || 0 : 0;
  for (let i = 0; i < plan.length; i++) {
    const p = plan[i];
    if (i >= SHEET_SYNC_MAX_PER_RUN) { out.left = plan.length - i; break; }
    let ev = null;
    try {
      ev = findOwnTagged_(cal, p.date, p.id);
      if (!ev) {
        if (madeToday >= SHEET_SYNC_MAX_PER_DAY) {
          haltSync_('1日に作る予定の上限（' + SHEET_SYNC_MAX_PER_DAY + '件）に届きました');
          out.left = plan.length - i;
          break;
        }
        ev = createFromPlan_(cal, p);
        madeToday++;
        out.created++;
      }
    } catch (err) {
      out.failed++;
      console.error('sheet sync: could not create ' + p.id + ': ' + sheetError_(err));
      haltSync_('予定を作れませんでした（' + p.id + '）：' + sheetError_(err));
      break;
    }
    try {
      writeRowById_(p.table, p.id, { 'カレンダーID': ev.getId() });
    } catch (err) {
      // 行が動いた・消えた：何も書かない。作った予定には印があるので、次の回はそれを使う（二重に作らない）
      out.moved++;
      console.warn('sheet sync: ' + sheetError_(err));
    }
  }
  writeJsonProp_(SHEET_SYNC_COUNT_PROP, { date: today, n: madeToday });
  const retried = retryDoneMarks_(cal);
  out.marks_retried = retried.done;
  out.marks_gave_up = retried.gave_up;
  return out;
}

/** その日（東京）の予定の中から、写しが作った予定（fcsheet＝id・fcsheet_src＝sync）を探す（無ければ null） */
function findOwnTagged_(cal, date, id) {
  const list = cal.getEvents(jstDate_(date, ''), jstDate_(addDays_(date, 1), ''));
  for (let i = 0; i < list.length; i++) {
    if (sheetTagOf_(list[i]) === id) return list[i];
  }
  return null;
}

/** 予定を作る。作った直後に印を付け、そのあと締切には前日の DEADLINE_REMIND_HM の通知を1つだけ付ける。
 *  作った後で失敗したら、作った予定を消してから例外を投げる（印の無い予定・半端な予定を残さない） */
function createFromPlan_(cal, p) {
  let ev;
  if (p.kind === 'deadline') {
    ev = cal.createAllDayEvent(p.title, jstDate_(p.date, ''));
  } else {
    const opts = {};
    if (p.place) opts.location = p.place;
    if (p.memo) opts.description = p.memo;
    ev = p.start
      ? cal.createEvent(p.title, jstDate_(p.date, p.start), jstDate_(p.date, p.end), opts)
      : cal.createAllDayEvent(p.title, jstDate_(p.date, ''), opts);
  }
  try {
    ev.setTag(SHEET_TAG_KEY, p.id);
    ev.setTag(SHEET_TAG_SRC_KEY, SHEET_TAG_SRC);
    if (p.kind === 'deadline') {
      ev.removeAllReminders();
      ev.addPopupReminder(remindMinutes_(DEADLINE_REMIND_HM));
    }
  } catch (err) {
    try { ev.deleteEvent(); } catch (err2) { /* 消せなくても止め具で次から作らない */ }
    throw err;
  }
  return ev;
}

/** ID を整える：ID が空の行（人がシートに直接書いた行）に ID を付け、同じ ID が2行以上あれば**上の行を残し**、
 *  下の行に新しい番号を振り直してカレンダーID を空にする（行をコピーして書き換えたとき、コピー元の予定とつながらないように）。
 *  やることの番号は「やること」と「完了・やめたもの」の両方の最大＋1。dryRun なら数えるだけ。
 *  { added, renumbered, duplicates（重なっている ID の一覧） } を返す */
function fixIds_(book, dryRun) {
  const out = { added: 0, renumbered: 0, duplicates: [] };
  const tasks = readTable_(book, SHEET_TABS.TASKS, SHEET_HEADERS.TASKS);
  const done = readTable_(book, SHEET_TABS.DONE, SHEET_HEADERS.DONE);
  fixIdsIn_(tasks, 'やること', SHEET_ID_PREFIX.TASK, idsOf_(tasks).concat(idsOf_(done)), dryRun, out);
  const events = readTable_(book, SHEET_TABS.EVENTS, SHEET_HEADERS.EVENTS);
  fixIdsIn_(events, '予定', SHEET_ID_PREFIX.EVENT, idsOf_(events), dryRun, out);
  return out;
}

function fixIdsIn_(table, nameHeader, prefix, allIds, dryRun, out) {
  const idCol = colOf_(table.map, 'ID');
  const nameCol = colOf_(table.map, nameHeader);
  const seen = {};
  const ids = allIds.slice();
  table.rows.forEach(function (row) {   // 上の行から順に見る
    const id = idKey_(row.d[idCol]);
    const name = row.d[nameCol];
    if (!cellText_(name)) return;
    const dup = id && seen[id];
    if (id && !dup) { seen[id] = true; return; }
    if (dup && out.duplicates.indexOf(id) < 0) out.duplicates.push(id);
    if (dryRun) { if (dup) out.renumbered++; else out.added++; return; }
    const next = nextId_(prefix, ids);
    const values = { 'ID': next };
    if (dup && colOf_(table.map, 'カレンダーID') >= 0) values['カレンダーID'] = '';
    // 書く直前にその行がまだ同じ（ID・名前が同じ）か確かめる。違えば書かない（次の回にやり直す）
    if (writeRowIf_(table, row.r, { 'ID': row.d[idCol], [nameHeader]: name }, values)) {
      ids.push(next);
      seen[next] = true;
      if (dup) out.renumbered++; else out.added++;
    }
  });
}

/** カレンダーID の予定を探す（その日の予定から探し、無ければ ID で引く）。無ければ null */
function findByCalId_(cal, calId, dateHint) {
  if (dateHint) {
    const list = cal.getEvents(jstDate_(dateHint, ''), jstDate_(addDays_(dateHint, 1), ''));
    for (let i = 0; i < list.length; i++) if (list[i].getId() === calId) return list[i];
  }
  return cal.getEventById(calId);
}

/** 完了した やること の予定の題名の頭に【完了 m/d】を付ける。
 *  'marked'・'not_found'・'skipped'（他人の予定・繰り返しの予定は書き換えない）・'retry'（あとでやり直す）を返す */
function markDoneOnCalendar_(calId, dateHint, doneDate) {
  try {
    return markDoneOnce_(CalendarApp.getDefaultCalendar(), calId, dateHint, doneDate);
  } catch (err) {
    const list = readJsonProp_(SHEET_CAL_RETRY_PROP, []);
    if (list.length < SHEET_RETRY_MAX) {
      list.push({ cal: calId, date: dateHint || '', done: doneDate, tries: 0 });
      writeJsonProp_(SHEET_CAL_RETRY_PROP, list);
    }
    return 'retry';
  }
}

function markDoneOnce_(cal, calId, dateHint, doneDate) {
  const ev = findByCalId_(cal, calId, dateHint);
  if (!ev) return 'not_found';
  if (!ev.isOwnedByMe() || ev.isRecurringEvent()) return 'skipped';
  ev.setTitle(doneTitle_(ev.getTitle(), doneDate));
  return 'marked';
}

/** 【完了 m/d】を付けられなかった予定をやり直す。1件につき SHEET_RETRY_TRIES 回まで（超えたら諦める）。
 *  { done（付けた・もう要らない数）, gave_up（諦めた数） } を返す */
function retryDoneMarks_(cal) {
  const list = readJsonProp_(SHEET_CAL_RETRY_PROP, []);
  const out = { done: 0, gave_up: 0 };
  if (!list.length) return out;
  const rest = [];
  list.forEach(function (x) {
    try {
      markDoneOnce_(cal, x.cal, x.date, x.done);
      out.done++;
    } catch (err) {
      const tries = (Number(x.tries) || 0) + 1;
      if (tries >= SHEET_RETRY_TRIES) out.gave_up++;
      else rest.push({ cal: x.cal, date: x.date, done: x.done, tries: tries });
    }
  });
  writeJsonProp_(SHEET_CAL_RETRY_PROP, rest);
  return out;
}
