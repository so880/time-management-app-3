/**
 * セルの型・表示形式（B9・B10・B11）、2行目の完了（B6）、他人の予定・繰り返しの予定と【完了】のやり直し（B7）、
 * 保留の上限（B12）を、作りもののシートとカレンダーで確かめる（実行：node --test gas/tests/）。
 * 作りもののシートは、文字の書式（@）でないセルに書いた文字を、本物と同じように日付・時刻・数・真偽に読み替える。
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
const row = (o) => TASK_HEAD.map((h) => (h in o ? o[h] : ''));
const today = formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd');
const plain = (v) => JSON.parse(JSON.stringify(v));
const addDays = loadGas(makeFakes().fakes).get('addDays_');
const d = (n) => addDays(today, n);
const jst = (ymd) => new Date(ymd + 'T00:00:00+09:00');
const timeCell = (h, m) => new Date(Date.UTC(1899, 11, 30, h - 9, m));   // 時刻だけのセルの値（1899-12-30）

function mk(taskRows, opts) {
  const o = opts || {};
  const tasks = new FakeSheet('やること', [TASK_HEAD, ...taskRows], 8);
  const done = new FakeSheet('完了・やめたもの', [DONE_HEAD], 7);
  const memo = new FakeSheet('思考メモ', [MEMO_HEAD]);
  const events = new FakeSheet('予定', [EVENT_HEAD]);
  const cal = new FakeCalendar();
  const env = makeFakes({ book: new FakeBook([tasks, done, memo, events]), cal, activeUser: 'owner',
    props: Object.assign({ TOKEN_HMAC_KEY: 'k', TOKEN_PC: PC, TOKEN_PHONE: PHONE, SHEET_ID: 'x' }, o.props || {}) });
  const g = loadGas(env.fakes);
  const call = (token, b) => plain(g.get('api')(Object.assign({ token }, b)));
  return { tasks, done, memo, events, cal, env, g, call };
}

test('B9：日付のセル（Date・表示形式 M/d）と時刻だけのセル（1899年の Date）を、値で正しく読む', () => {
  const s = mk([
    row({ 'やること': 'A', 'ID': 'T001', '締切日': jst(d(0)), '締切時刻': timeCell(23, 59) }),
    row({ 'やること': 'B', 'ID': 'T002', '締切日': jst(d(3)), '目安(分)': 600 }),
  ]);
  s.tasks.dateFmt = (v) => formatDate(v, 'Asia/Tokyo', 'MM/dd').replace(/^0/, '').replace('/0', '/');   // 表示は「12/1」の形
  const r = s.call(PHONE, { action: 'sheet_today' });
  assert.equal(r.tier1[0].id, 'T001');
  assert.equal(r.tier1[0].due, d(0));
  assert.equal(r.tier1[0].due_time, '23:59');
  assert.equal(r.tier1[1].id, 'T002');
  assert.equal(r.tier1[1].today_min, 150);
});

test('B9：文字で入った日付（12/1・12月1日・2026年12月1日）も読み、読めない値は自己点検に出す', () => {
  const s = mk([
    row({ 'やること': 'A', 'ID': 'T001', '締切日': '12月1日' }),
    row({ 'やること': 'B', 'ID': 'T002', '締切日': 'あとで', '締切時刻': '夜' }),
  ]);
  s.tasks.fmt['2,12'] = '@'; s.tasks.fmt['3,12'] = '@';
  const r = s.call(PC, { action: 'sheet_tasks' });
  assert.equal(r.ok, true);
  const logs = [];
  s.g.ctx.Logger = { log: (x) => logs.push(String(x)) };
  s.g.get('sheetSelfCheck')();
  assert.match(logs.join('\n'), /読めない値 1 行 T002（締切日・締切時刻）/);
});

test('B10：自由な文字（1/2・TRUE・12:30・123）は、日付・真偽・時刻・数に変わらずに文字のまま入る', () => {
  const s = mk([]);
  for (const [i, text] of ['1/2', 'TRUE', '12:30', '123'].entries()) {
    assert.equal(s.call(PHONE, { action: 'memo_add', text, req_id: 'm' + i }).ok, true);
  }
  assert.deepEqual(s.memo.column('メモ'), ['1/2', 'TRUE', '12:30', '123']);
  const routed = s.call(PHONE, { action: 'memo_route', id: 'M001', to: 'task', name: 'TRUE', next_step: '3/4', req_id: 'r' });
  assert.equal(routed.ok, true);
  assert.equal(s.tasks.column('やること')[0], 'TRUE');
  assert.equal(s.tasks.column('次にやる一歩')[0], '3/4');
  assert.equal(s.tasks.column('ID')[0], 'T001');
});

test('B11：取り込みの了承は、チェックボックスの true だけ（文字の TRUE・○ は了承しない）', () => {
  const s = mk([], { props: {} });
  s.cal.createEvent('A', new Date(d(1) + 'T09:00:00+09:00'), new Date(d(1) + 'T10:00:00+09:00'));
  s.cal.createEvent('B', new Date(d(2) + 'T09:00:00+09:00'), new Date(d(2) + 'T10:00:00+09:00'));
  s.cal.createEvent('C', new Date(d(3) + 'T09:00:00+09:00'), new Date(d(3) + 'T10:00:00+09:00'));
  s.g.get('sheetImportPreview')();
  const tab = s.env.book.getSheetByName('取込候補');
  tab.data[1][0] = true; tab.data[2][0] = 'TRUE'; tab.data[3][0] = '○';
  s.g.get('sheetImportConfirm')();
  assert.deepEqual(s.events.column('予定'), ['A']);
  assert.equal(formatDate(s.events.column('日付')[0], 'Asia/Tokyo', 'yyyy-MM-dd'), d(1));   // 予定タブの日付は日付として入る
});

test('B6：2行目（数式のある行）を完了にすると、3行目の値を2行目に写して3行目を消す（ほかの行は動かさない）', () => {
  const s = mk([row({ 'やること': 'A', 'ID': 'T001' }), row({ 'やること': 'B', 'ID': 'T002', '締切日': jst(d(5)) }),
    row({ 'やること': 'C', 'ID': 'T003' })]);
  let deleted = null;
  const orig = s.tasks.deleteRow.bind(s.tasks);
  s.tasks.deleteRow = (r) => { deleted = r; orig(r); };
  assert.equal(s.call(PC, { action: 'task_complete', id: 'T001', req_id: 'a' }).ok, true);
  assert.equal(deleted, 3);
  assert.deepEqual(s.tasks.column('ID'), ['T002', 'T003']);
  assert.equal(s.tasks.formula(2, 8), '=ARRAYFORMULA(1)');
  assert.equal(formatDate(s.tasks.data[1][TASK_HEAD.indexOf('締切日')], 'Asia/Tokyo', 'yyyy-MM-dd'), d(5));   // 値の型も保つ
  // 1行だけのときは中身だけ消す
  const one = mk([row({ 'やること': 'A', 'ID': 'T001' })]);
  assert.equal(one.call(PC, { action: 'task_complete', id: 'T001', req_id: 'a' }).ok, true);
  assert.deepEqual(one.tasks.column('ID'), []);
  assert.equal(one.tasks.formula(2, 8), '=ARRAYFORMULA(1)');
});

test('B7：他人の予定・繰り返しの予定には【完了】を付けない', () => {
  for (const kind of ['owned', 'recurring']) {
    const s = mk([row({ 'やること': 'A', 'ID': 'T001', '締切日': d(1), 'カレンダーID': 'ev-x' })]);
    const ev = s.cal.createAllDayEvent('【大学・締切】A', jst(d(1)));
    ev.id = 'ev-x';
    if (kind === 'owned') ev.owned = false; else ev.recurring = true;
    const r = s.call(PC, { action: 'task_complete', id: 'T001', req_id: 'a' });
    assert.equal(r.calendar, 'skipped');
    assert.equal(ev.getTitle(), '【大学・締切】A');
  }
});

test('B7：【完了】のやり直しは1件3回まで。超えたら諦めて結果に出す', () => {
  const s = mk([row({ 'やること': 'A', 'ID': 'T001', '締切日': d(1), 'カレンダーID': 'ev-x' })],
    { props: { SHEET_TASK_CAL_ON: 'x' } });
  const ev = s.cal.createAllDayEvent('【大学・締切】A', jst(d(1)));
  ev.id = 'ev-x';
  ev.setTitle = () => { throw new Error('calendar down'); };
  assert.equal(s.call(PC, { action: 'task_complete', id: 'T001', req_id: 'a' }).calendar, 'retry');
  const sync = () => plain(s.g.get('syncSheetToCalendar_')(false));
  assert.equal(sync().marks_gave_up, 0);
  assert.equal(sync().marks_gave_up, 0);
  assert.equal(sync().marks_gave_up, 1);
  assert.deepEqual(JSON.parse(s.env.props.SHEET_CAL_RETRY), []);
});

test('B12：スマホの完了（保留）は40件まで。名前は短くして、プロパティの上限（9KB）に収まる', () => {
  const rows = [];
  for (let i = 1; i <= 41; i++) rows.push(row({ 'やること': 'あ'.repeat(100), 'ID': 'T' + String(i).padStart(3, '0') }));
  const s = mk(rows);
  for (let i = 1; i <= 40; i++) {
    assert.equal(s.call(PHONE, { action: 'task_complete', id: 'T' + String(i).padStart(3, '0'), req_id: 'p' + i }).ok, true);
  }
  assert.equal(s.call(PHONE, { action: 'task_complete', id: 'T041', req_id: 'p41' }).error, 'too many pending');
  assert.ok(Buffer.byteLength(s.env.props.SHEET_PENDING_DONE, 'utf8') < 9 * 1024);
});

test('予定タブの行：終了が空なら長さ0分（特例にならない）。開始が無ければ終日', () => {
  const s = mk([], { props: { SHEET_EVENT_CAL_ON: 'x' } });
  s.events.data.push(['E001', jst(d(2)), timeCell(10, 0), '', '就活', '一次面接', '', '', '', '']);
  s.events.data.push(['E002', jst(d(3)), '', '', '', '休み', '', '', '', '']);
  s.events.data.push(['E003', jst(d(4)), timeCell(13, 0), timeCell(16, 10), '大学', '実験', '', '', '', '']);
  s.g.get('syncSheetToCalendar_')(false);
  const by = (id) => s.cal.events.find((e) => e.tags.fcsheet === id);
  assert.equal(by('E001').start.getTime(), by('E001').end.getTime());
  assert.equal(by('E002').allday, true);
  assert.equal(by('E003').end.getTime() - by('E003').start.getTime(), 190 * 60000);
  assert.deepEqual(by('E003').reminders, []);   // 予定の通知はカレンダーの既定のまま
});
