/**
 * スプレッドシート連携の口・写し・取り込み・照合を、作りもののシートとカレンダーで確かめる（実行：node --test gas/tests/）。
 * 本物の Google には触れない。作りもののシートは、数式の列に書く・数式のある行を消すと例外を出す（gas_env.js）。
 */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { loadGas, makeFakes, FakeSheet, FakeBook, FakeCalendar, formatDate } = require('./gas_env');

const PC = 'pc-test-token-0123456789';
const PHONE = 'phone-test-token';
const TASK_HEAD = ['状態', '区分', 'やること', '締切・日時', '次にやる一歩', '目安(分)', '実際(分)', '外れ度', '振り返り',
  'メモ', '出どころ', '締切日', '締切時刻', 'やる日', 'ID', 'やった時間(分)', 'カレンダーID'];
const DONE_HEAD = ['終わった日', '区分', 'やること', '結果', '目安(分)', '実際(分)', '外れ度', '振り返り', 'ID', '締切日'];
const MEMO_HEAD = ['ID', '書いた日時', 'メモ', '状態', '振り分けた日時', '行き先ID'];
const EVENT_HEAD = ['ID', '日付', '開始', '終了', '区分', '予定', '場所', 'メモ', '状態', 'カレンダーID'];

const today = formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd');
const plain = (v) => JSON.parse(JSON.stringify(v));

function taskRow(o) {
  return TASK_HEAD.map((h) => (h in o ? o[h] : ''));
}

/** 作りものの一式を作る。opts.props でプロパティを足す */
function setup(opts) {
  const o = opts || {};
  const base = loadGas(makeFakes().fakes);   // 日付の計算だけに使う
  const add = base.get('addDays_');
  const d = (n) => add(today, n);
  const tasks = new FakeSheet('やること', [TASK_HEAD,
    taskRow({ '状態': '未着手', '区分': '大学', 'やること': 'レポート', 'ID': 'T001', '締切日': d(0), 'カレンダーID': 'ev-old@google.com', 'やった時間(分)': 30 }),
    taskRow({ '状態': '進行中', '区分': '就活', 'やること': 'ES提出', 'ID': 'T002', '締切日': d(3), '締切時刻': '23:59', '目安(分)': 600 }),
    taskRow({ '状態': '未着手', '区分': '生活', 'やること': '買い出し', 'ID': 'T003', '締切日': d(20) }),
    taskRow({ '状態': '未着手', '区分': '開発', 'やること': '設計メモ', 'ID': 'T004' }),
  ], 8);
  const done = new FakeSheet('完了・やめたもの', [DONE_HEAD, [d(-5), '大学', '古い課題', '完了', 60, 50, '', '', 'T039', '']], 7);
  const memo = new FakeSheet('思考メモ', [MEMO_HEAD, ['M025', '2026-11-01 10:00', '思いつき', '未振り分け', '', '']]);
  const events = new FakeSheet('予定', [EVENT_HEAD, ['E001', d(0), '09:00', '10:30', '大学', '実験', '', '', '', 'ev-class@google.com']]);
  const book = new FakeBook([tasks, done, memo, events]);
  const cal = new FakeCalendar();
  const old = cal.createAllDayEvent('【大学・締切】レポート', new Date(d(0) + 'T00:00:00+09:00'));
  old.id = 'ev-old@google.com';
  const env = makeFakes({
    book, cal, activeUser: o.activeUser,
    props: Object.assign({ TOKEN_HMAC_KEY: 'key', TOKEN_PC: PC, TOKEN_PHONE: PHONE, SHEET_ID: 'x' }, o.props || {}),
  });
  const g = loadGas(env.fakes);
  const call = (token, body) => plain(g.get('api')(Object.assign({ token }, body)));
  return { g, env, call, tasks, done, memo, events, cal, d };
}

test('合言葉が違えば何も返さず何も書かない', () => {
  const s = setup();
  const before = [s.tasks.writes, s.memo.writes];
  const r = s.call('wrong', { action: 'memo_add', text: 'x', req_id: 'r1' });
  assert.equal(r.ok, false);
  assert.match(r.error, /^bad token/);
  assert.equal(r.rows, undefined);
  assert.deepEqual([s.tasks.writes, s.memo.writes], before);
  assert.equal(s.call('', { action: 'sheet_today' }).ok, false);
});

test('スマホに許すのは見る・思考メモ・振り分け・完了（保留）だけ', () => {
  const s = setup();
  for (const action of ['task_add_minutes', 'task_pending_clear', 'sheet_cap_set', 'sheet_import_preview',
    'sheet_import_confirm', 'sheet_match_preview', 'sheet_match_confirm', 'task_pending_list', 'sync_events', 'list_events']) {
    assert.equal(s.call(PHONE, { action, id: 'T001', minutes: 30, req_id: 'r-' + action }).error, 'unknown action', action);
  }
  assert.equal(s.call(PHONE, { action: 'sheet_today' }).ok, true);
});

test('今日の内容：3段・今日の分・予定・表示用の文字・上限', () => {
  const s = setup();
  const r = s.call(PHONE, { action: 'sheet_today' });
  assert.equal(r.ok, true);
  assert.equal(r.date, today);
  assert.equal(r.cap_min, 90);
  assert.deepEqual(r.tier1.map((t) => t.id), ['T001', 'T002']);   // T001 締切が今日、T002 は 600÷4=150 > 90
  assert.equal(r.tier1[1].today_min, 150);
  assert.equal(r.tier1[0].today_min, null);
  assert.deepEqual(r.tier2.map((t) => t.id), []);
  assert.deepEqual(r.tier3.map((t) => t.id), ['T003', 'T004']);
  assert.equal(r.events[0].title, '【大学】実験');
  assert.match(r.text, /09:00〜10:30 【大学】実験/);
  // 上限を上げると T002 は今週締切へ（上限は PC だけが変えられる）
  assert.equal(s.call(PC, { action: 'sheet_cap_set', minutes: 200, req_id: 'cap1' }).cap_min, 200);
  const r2 = s.call(PHONE, { action: 'sheet_today' });
  assert.equal(r2.cap_min, 200);
  assert.deepEqual(r2.tier2.map((t) => t.id), ['T002']);
  assert.equal(s.call(PC, { action: 'sheet_cap_set', minutes: 5000, req_id: 'cap2' }).ok, false);
});

test('書き込みには req_id が要り、同じ req_id は2回実行しない', () => {
  const s = setup();
  assert.equal(s.call(PC, { action: 'task_add_minutes', id: 'T002', minutes: 25 }).error, 'req_id required');
  const a = s.call(PC, { action: 'task_add_minutes', id: 'T002', minutes: 25, req_id: 'same' });
  const b = s.call(PC, { action: 'task_add_minutes', id: 'T002', minutes: 25, req_id: 'same' });
  assert.equal(a.done_min, 25);
  assert.equal(b.done_min, 25);
  assert.equal(b.duplicate, true);
  assert.equal(s.tasks.column('やった時間(分)')[1], 25);
  assert.equal(s.call(PC, { action: 'task_add_minutes', id: 'T002', minutes: 0, req_id: 'z' }).ok, false);
});

test('スマホの完了は保留に記録するだけ。PC の完了で行が移り、実際(分)・【完了 m/d】が付き、数式は壊れない', () => {
  const s = setup();
  const p = s.call(PHONE, { action: 'task_complete', id: 't001', req_id: 'p1' });
  assert.equal(p.pending, true);
  assert.deepEqual(s.tasks.column('ID'), ['T001', 'T002', 'T003', 'T004']);   // 行は動かない
  assert.equal(s.tasks.column('状態')[0], '未着手');                          // 状態も変えない
  assert.equal(s.done.column('ID').length, 1);
  assert.equal(s.call(PHONE, { action: 'sheet_today' }).tier1[0].pending_done, true);
  const list = s.call(PC, { action: 'task_pending_list' });
  assert.deepEqual(list.items.map((x) => [x.id, x.exists]), [['T001', true]]);

  // T001 は2行目（「外れ度」の ARRAYFORMULA がある行）。行を消さずに詰める
  const c = s.call(PC, { action: 'task_complete', id: 'T001', minutes: 95, req_id: 'c1' });
  assert.equal(c.ok, true);
  assert.equal(c.calendar, 'marked');
  assert.deepEqual(s.tasks.column('ID'), ['T002', 'T003', 'T004']);
  assert.equal(s.tasks.formula(2, 8), '=ARRAYFORMULA(1)');
  assert.deepEqual(s.done.column('ID'), ['T039', 'T001']);
  assert.equal(s.done.column('実際(分)')[1], 95);
  assert.equal(formatDate(s.done.column('終わった日')[1], 'Asia/Tokyo', 'yyyy-MM-dd'), today);   // 日付として入る
  assert.equal(s.cal.getEventById('ev-old@google.com').getTitle().indexOf('【完了 '), 0);
  assert.deepEqual(s.call(PC, { action: 'task_pending_list' }).items, []);
  // もう一度呼んでも二重にならない
  assert.equal(s.call(PC, { action: 'task_complete', id: 'T001', req_id: 'c2' }).already, true);
  assert.equal(s.done.column('ID').length, 2);
});

test('PC の完了：minutes が無ければ やった時間(分) を実際(分) にする。数式の無い行は行ごと消す', () => {
  const s = setup();
  s.call(PC, { action: 'task_add_minutes', id: 'T003', minutes: 40, req_id: 'a' });
  const c = s.call(PC, { action: 'task_complete', id: 'T003', req_id: 'b' });
  assert.equal(c.actual_min, 40);
  assert.equal(c.calendar, 'none');
  assert.deepEqual(s.tasks.column('ID'), ['T001', 'T002', 'T004']);
});

test('思考メモ：足す・未振り分けを読む・やることへ／予定へ／捨てる', () => {
  const s = setup();
  const a = s.call(PHONE, { action: 'memo_add', text: '=1+1 新しい考え', req_id: 'm1' });
  assert.equal(a.id, 'M026');
  assert.equal(s.memo.column('メモ')[1], "'=1+1 新しい考え");   // 数式として読まれない
  assert.deepEqual(s.call(PHONE, { action: 'memo_list' }).rows.map((x) => x.id), ['M025', 'M026']);

  const t = s.call(PHONE, { action: 'memo_route', id: 'M025', to: 'task', name: '卒論の章立て', category: '大学',
    due: s.d(10), due_time: '9:00', estimate: '120', next_step: '目次を書く', req_id: 'm2' });
  assert.equal(t.dest_id, 'T040');   // やることと完了の両方の最大（T039）＋1
  const row = s.tasks.data[s.tasks.data.length - 1];
  assert.equal(row[TASK_HEAD.indexOf('ID')], 'T040');
  assert.equal(formatDate(row[TASK_HEAD.indexOf('締切時刻')], 'Etc/GMT-9', 'HH:mm'), '09:00');   // 時刻として入る
  assert.equal(Object.prototype.toString.call(row[TASK_HEAD.indexOf('締切日')]), '[object Date]');                                 // 日付として入る
  assert.equal(formatDate(row[TASK_HEAD.indexOf('締切日')], 'Asia/Tokyo', 'yyyy-MM-dd'), s.d(10));
  assert.equal(s.tasks.fmt[s.tasks.data.length + ',' + (TASK_HEAD.indexOf('やること') + 1)], '@');   // 文字の列は文字の書式
  assert.equal(row[TASK_HEAD.indexOf('出どころ')], '思考メモ M025');
  assert.match(row[TASK_HEAD.indexOf('締切・日時')], /^\d+\/\d+\(.\) 09:00$/);
  assert.equal(s.memo.column('状態')[0], 'やることへ');
  assert.equal(s.memo.column('行き先ID')[0], 'T040');
  assert.equal(s.call(PHONE, { action: 'memo_route', id: 'M025', to: 'drop', req_id: 'm3' }).error, 'memo already routed');

  const e = s.call(PHONE, { action: 'memo_route', id: 'M026', to: 'event', title: '歯医者', date: s.d(2), start: '15:00',
    end: '16:00', category: '生活', req_id: 'm4' });
  assert.equal(e.dest_id, 'E002');
  assert.equal(s.events.column('予定')[1], '歯医者');
  assert.deepEqual(s.call(PHONE, { action: 'memo_list' }).rows, []);
  assert.equal(s.call(PHONE, { action: 'memo_route', id: 'M999', to: 'keep', req_id: 'm5' }).error, 'memo not found');
  assert.equal(s.call(PHONE, { action: 'memo_route', id: 'M026', to: 'other', req_id: 'm6' }).ok, false);
});

test('やること・予定を読む', () => {
  const s = setup();
  const r = s.call(PHONE, { action: 'sheet_tasks', include_done: true });
  assert.equal(r.rows.length, 4);
  assert.equal(r.rows[0]['やること'], 'レポート');
  assert.equal(r.rows[0].tier, 1);
  assert.equal(r.done_rows[0]['ID'], 'T039');
  const ev = s.call(PHONE, { action: 'sheet_events', from: s.d(0), to: s.d(1) });
  assert.deepEqual(ev.rows.map((x) => x.id), ['E001']);
  assert.equal(s.call(PHONE, { action: 'sheet_events', from: s.d(0), to: s.d(500) }).ok, false);
});

test('見出しが足りなければ何も書かない', () => {
  const s = setup();
  s.memo.data[0][2] = '内容';   // 「メモ」の見出しを別の名前に
  const r = s.call(PHONE, { action: 'memo_add', text: 'x', req_id: 'h1' });
  assert.equal(r.ok, false);
  assert.match(r.error, /見出しがありません：メモ/);
  assert.equal(s.memo.data.length, 2);
});

test('カレンダーへの写し：取り込み・照合の確定の前は作らない。締切はすべて終日（時刻は題名）、前日の通知、二重に作らない', () => {
  const s = setup({ activeUser: 'owner' });
  const sync = s.g.get('syncSheetToCalendar_');
  const n0 = s.cal.events.length;
  sync(false);
  assert.equal(s.cal.events.length, n0);   // どちらもオフ

  s.env.props.SHEET_EVENT_CAL_ON = 'x';
  s.env.props.SHEET_TASK_CAL_ON = 'x';
  s.events.data.push(['', s.d(1), '13:00', '', '就活', '一次面接', '', '', '', '']);   // ID もカレンダーID も空（人が書いた行）
  s.tasks.data.push(taskRow({ 'やること': '手で書いた行', '締切日': s.d(-1) }));          // 締切が過ぎた行は写さない
  const r = plain(sync(false));
  assert.equal(r.failed, 0);
  assert.equal(r.ids_added, 2);
  const byTag = (id) => s.cal.events.find((e) => e.tags.fcsheet === id);
  const es = byTag('T002');   // 締切時刻あり → それでも終日。時刻は題名に、通知は前日 20:00
  assert.equal(es.allday, true);
  assert.equal(es.title, '【就活・締切】ES提出（23:59）');
  assert.deepEqual(es.reminders, [240]);
  assert.equal(es.tags.fcsheet_src, 'sync');
  const t3 = byTag('T003');   // 締切時刻なし → 終日
  assert.equal(t3.allday, true);
  assert.deepEqual(t3.reminders, [240]);
  const e2 = byTag('E002');   // 終了が空 → 長さ0分（特例にならない）
  assert.equal(e2.title, '【就活】一次面接');
  assert.equal(e2.start.getTime(), e2.end.getTime());
  assert.equal(byTag('T001'), undefined);   // カレンダーID が入っている行は作らない
  assert.equal(byTag('T004'), undefined);   // 締切日が無い
  assert.equal(s.tasks.column('カレンダーID')[1], es.id);
  assert.equal(s.events.column('ID')[1], 'E002');
  assert.equal(s.tasks.column('ID')[4], 'T040');
  const count = s.cal.events.length;
  sync(false);
  assert.equal(s.cal.events.length, count);   // 2回目は何も作らない
});

test('写しで書き戻す前に止まっても、次の回は印を見て二重に作らない', () => {
  const s = setup();
  s.env.props.SHEET_TASK_CAL_ON = 'x';
  const ev = s.cal.createAllDayEvent('【生活・締切】買い出し', new Date(s.d(20) + 'T00:00:00+09:00'));
  ev.setTag('fcsheet', 'T003');
  ev.setTag('fcsheet_src', 'sync');   // 写しが作った予定
  const n = s.cal.events.length;
  s.g.get('syncSheetToCalendar_')(false);
  assert.equal(s.tasks.column('カレンダーID')[2], ev.id);
  assert.equal(s.cal.events.filter((e) => e.tags.fcsheet === 'T003').length, 1);
  assert.equal(s.cal.events.length, n + 1);   // T002 の分だけ
});

test('締切の予定は時刻があっても終日（長さ0分の時刻つきの予定を作らない）', () => {
  const s = setup();
  s.env.props.SHEET_TASK_CAL_ON = 'x';
  s.g.get('syncSheetToCalendar_')(false);
  const made = s.cal.events.filter((e) => e.tags.fcsheet_src === 'sync');
  assert.ok(made.length >= 2);
  assert.ok(made.every((e) => e.allday));
});

test('list_events の返事にシートの印（sheetId）を足す（既存の項目はそのまま）', () => {
  const s = setup();
  const ev = s.cal.createEvent('【大学】実験', new Date(s.d(1) + 'T09:00:00+09:00'), new Date(s.d(1) + 'T10:00:00+09:00'));
  ev.setTag('fcsheet', 'E001');
  ev.setTag('fcsheet_src', 'sync');
  const other = s.cal.createAllDayEvent('ほかの印', new Date(s.d(1) + 'T00:00:00+09:00'));
  other.setTag('fcsheet', 'T001');   // 写しが作っていない予定の印は返さない
  const r = s.call(PC, { action: 'list_events', range_start: s.d(0), range_end: s.d(2) });
  assert.equal(r.ok, true);
  const got = r.events.find((x) => x.id === ev.id);
  assert.equal(got.sheetId, 'E001');
  for (const k of ['id', 'title', 'allday', 'date', 'endDate', 'start', 'end', 'location', 'created', 'recurring', 'ownedByMe']) {
    assert.ok(k in got, k);
  }
  assert.equal(r.events.find((x) => x.id === 'ev-old@google.com').sheetId, '');
  assert.equal(r.events.find((x) => x.id === other.id).sheetId, '');
});

test('シートのコピーで確定したあと SHEET_ID を本物に替えると、本物で確定するまで写さない', () => {
  const s = setup();
  s.env.props.SHEET_TASK_CAL_ON = 'copy-id';
  s.env.props.SHEET_EVENT_CAL_ON = 'copy-id';
  const n = s.cal.events.length;
  s.g.get('syncSheetToCalendar_')(false);
  assert.equal(s.cal.events.length, n);
});

test('照合：写しが作った予定・他人の予定・繰り返しの予定は候補に出さない（外した数を結果に出す）', () => {
  const s = setup({ activeUser: 'owner' });
  const logs = [];
  s.g.ctx.Logger = { log: (x) => logs.push(String(x)) };
  const at = (n, hm) => new Date(s.d(n) + 'T' + hm + ':00+09:00');
  const mine = s.cal.createEvent('【就活・締切】ES提出', at(3, '23:00'), at(3, '23:00'));
  const synced = s.cal.createAllDayEvent('【就活・締切】ES提出（23:59）', at(3, '00:00'));
  synced.setTag('fcsheet', 'T002'); synced.setTag('fcsheet_src', 'sync');
  const invited = s.cal.createEvent('ES提出 説明', at(3, '10:00'), at(3, '11:00'));
  invited.owned = false;
  const weekly = s.cal.createEvent('ES提出 練習', at(3, '12:00'), at(3, '13:00'));
  weekly.recurring = true;
  s.g.get('sheetMatchPreview')();
  const ids = s.env.book.getSheetByName('照合候補').column('カレンダーID');
  assert.ok(ids.includes(mine.id));
  for (const ev of [synced, invited, weekly]) assert.ok(!ids.includes(ev.id));
  assert.match(logs.join('\n'), /"excluded":\{"not_mine":1,"recurring":1\}/);
});

test('照合の前に、ID の空のやることへ ID を付けて候補に入れる', () => {
  const s = setup({ activeUser: 'owner' });
  s.tasks.data.push(taskRow({ 'やること': 'ID の無い課題', '締切日': s.d(4) }));
  s.g.get('sheetMatchPreview')();
  assert.equal(s.tasks.column('ID')[4], 'T040');
  assert.ok(s.env.book.getSheetByName('照合候補').column('ID').includes('T040'));
});

test('エディタ・トリガー用の関数は、持ち主でなければ何もしない', () => {
  const anon = setup();
  anon.g.get('sheetImportPreview')();
  anon.g.get('sheetMatchConfirm')();
  anon.g.get('sheetSyncTrigger')({ triggerUid: '123' });
  assert.equal(anon.env.book.getSheetByName('取込候補'), null);
  assert.equal(anon.env.props.SHEET_TASK_CAL_ON, undefined);
  const owner = setup({ activeUser: 'owner' });
  owner.g.get('sheetImportPreview')();
  assert.notEqual(owner.env.book.getSheetByName('取込候補'), null);
});

test('予定の初回取り込み：候補のタブに書くだけ → 了承した行だけ確定（締切・【完了 などは外す）', () => {
  const s = setup({ activeUser: 'owner' });
  const at = (n, hm) => new Date(s.d(n) + 'T' + hm + ':00+09:00');
  const c1 = s.cal.createEvent('【大学】ソフトウェア工学', at(1, '13:00'), at(1, '16:10'));
  c1.recurring = true;
  const c2 = s.cal.createEvent('【大学】ソフトウェア工学', at(8, '13:00'), at(8, '16:10'));
  c2.id = c1.id; c2.recurring = true;   // 繰り返しの予定は、回ごとに同じ ID
  s.cal.createEvent('ES締切', at(2, '23:59'), at(2, '23:59'));
  s.cal.createEvent('【完了 11/30】面接', at(2, '10:00'), at(2, '11:00'));
  const inv = s.cal.createEvent('会社説明会', at(3, '10:00'), at(3, '11:00'));
  inv.owned = false;
  s.g.get('sheetImportPreview')();
  const tab = s.env.book.getSheetByName('取込候補');
  const titles = tab.column('予定');
  assert.ok(titles.includes('ソフトウェア工学'));
  assert.ok(!titles.some((t) => /締切|完了/.test(t)));
  assert.ok(!titles.includes('実験'));   // すでに予定タブにある（E001）
  assert.equal(tab.column('予定').filter((t) => t === 'ソフトウェア工学').length, 2);
  assert.equal(tab.column('自分で作成')[tab.column('予定').indexOf('会社説明会')], 'いいえ（招待）');
  assert.equal(s.events.data.length, 2);   // 予定タブには書かない
  // 2回目は書かない（了承の印を消さない）
  tab.data[1][0] = true;
  s.g.get('sheetImportPreview')();
  assert.equal(tab.data[1][0], true);

  // 授業の2回分を了承して確定
  tab.data.forEach((row, i) => { if (i > 0 && row[5] === 'ソフトウェア工学') row[0] = true; else if (i > 0) row[0] = false; });
  s.g.get('sheetImportConfirm')();
  assert.deepEqual(s.events.column('ID'), ['E001', 'E002', 'E003']);
  assert.deepEqual(s.events.column('区分').slice(1), ['大学', '大学']);
  assert.deepEqual(s.events.column('カレンダーID').slice(1), [c1.id, c1.id]);
  assert.equal(s.env.props.SHEET_EVENT_CAL_ON, 'x');   // 確定したシートの ID
  s.g.get('sheetImportConfirm')();   // もう一度確定しても増えない
  assert.equal(s.events.column('ID').length, 3);
  // 取り込んだ行はカレンダーID があるので、写しで作り直さない
  const n = s.cal.events.length;
  s.g.get('syncSheetToCalendar_')(false);
  assert.equal(s.cal.events.length, n);
});

test('既存のやることとカレンダーの締切の予定の照合：了承した行だけカレンダーIDを埋め、二重に作らない', () => {
  const s = setup({ activeUser: 'owner' });
  const ev = s.cal.createEvent('【就活・締切】ES 提出', new Date(s.d(3) + 'T23:59:00+09:00'), new Date(s.d(3) + 'T23:59:00+09:00'));
  s.cal.createEvent('友達とランチ', new Date(s.d(3) + 'T12:00:00+09:00'), new Date(s.d(3) + 'T13:00:00+09:00'));
  s.g.get('sheetMatchPreview')();
  const tab = s.env.book.getSheetByName('照合候補');
  const ids = tab.column('ID');
  assert.ok(ids.includes('T002') && ids.includes('T003'));
  assert.ok(!ids.includes('T001'));   // すでにカレンダーID がある
  assert.ok(!ids.includes('T004'));   // 締切日が無い
  assert.ok(!tab.column('予定の題名').includes('友達とランチ'));
  const r = ids.indexOf('T002') + 1;
  assert.equal(tab.data[r][9], ev.id);
  assert.equal(s.env.props.SHEET_TASK_CAL_ON, undefined);   // 確定まで締切の写しはオフ
  tab.data[r][0] = true;
  s.g.get('sheetMatchConfirm')();
  assert.equal(s.tasks.column('カレンダーID')[1], ev.id);
  assert.deepEqual(ev.tags, {});   // 既存の予定には印を付けない
  assert.equal(tab.data[r][10], '確定');
  assert.equal(s.env.props.SHEET_TASK_CAL_ON, 'x');
  const n = s.cal.events.length;
  s.g.get('syncSheetToCalendar_')(false);
  assert.equal(s.cal.events.filter((e) => e.tags.fcsheet === 'T002').length, 0);   // つないだ予定を作り直さない
  assert.equal(s.cal.events.length, n + 1);   // 了承しなかった T003 だけ新しく作る
});

test('自己点検は何も書かず、作る予定の一覧をログに出す', () => {
  const s = setup({ activeUser: 'owner' });
  const logs = [];
  s.g.ctx.Logger = { log: (x) => logs.push(String(x)) };
  const before = [s.tasks.writes, s.events.writes, s.cal.events.length];
  s.g.get('sheetSelfCheck')();
  assert.deepEqual([s.tasks.writes, s.events.writes, s.cal.events.length], before);
  const text = logs.join('\n');
  assert.match(text, /タブ「やること」：見出し OK/);
  assert.match(text, /「外れ度」の数式：あり/);
  assert.match(text, /締切 T002 \d{4}-\d{2}-\d{2} 終日（通知：前日 20:00）/);
  assert.ok(!text.includes('ES提出') && !text.includes('買い出し'));   // 題名は出さない
  assert.ok(!text.includes(PC) && !text.includes(PHONE));   // 合言葉は出さない
});

test('TOKEN_PC が未設定でも、スマホのシートの口は動き、PC だけの口は合言葉が違うときと同じ返事', () => {
  const s = setup({ props: { TOKEN_PC: 'CHANGE_ME' } });
  assert.equal(s.call(PHONE, { action: 'sheet_today' }).ok, true);
  assert.match(s.call('anything', { action: 'sync_events' }).error, /^bad token/);
  assert.equal(s.env.cache.token_fails, undefined);   // 試した回数に数えない
});

test('スマホの既存の口はそのまま動く', () => {
  const s = setup();
  assert.match(s.call(PHONE, { action: 'get_choices' }).error, /PC からまだ届いていません/);
  assert.equal(s.call(PHONE, { action: 'timer_state' }).running, false);
});
