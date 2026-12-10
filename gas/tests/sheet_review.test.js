/**
 * 点検（2026-11-30）で見つかった問題の再現と、直したあとの動きのテスト（実行：node --test gas/tests/）。
 * B1：ID の重なり／B2：予定を作った後の失敗で増え続ける／B3：ほかの印の付いた予定を自分のものとして使う／B4：処理の途中の並べ替え
 */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { loadGas, makeFakes, FakeSheet, FakeBook, FakeCalendar, formatDate } = require('./gas_env');

const PC = 'pc-test-token-0123456789';
const TASK_HEAD = ['状態', '区分', 'やること', '締切・日時', '次にやる一歩', '目安(分)', '実際(分)', '外れ度', '振り返り',
  'メモ', '出どころ', '締切日', '締切時刻', 'やる日', 'ID', 'やった時間(分)', 'カレンダーID'];
const DONE_HEAD = ['終わった日', '区分', 'やること', '結果', '目安(分)', '実際(分)', '外れ度', '振り返り', 'ID', '締切日'];
const MEMO_HEAD = ['ID', '書いた日時', 'メモ', '状態', '振り分けた日時', '行き先ID'];
const EVENT_HEAD = ['ID', '日付', '開始', '終了', '区分', '予定', '場所', 'メモ', '状態', 'カレンダーID'];
const row = (o) => TASK_HEAD.map((h) => (h in o ? o[h] : ''));
const today = formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd');
const plain = (v) => JSON.parse(JSON.stringify(v));

function mk(taskRows, opts) {
  const o = opts || {};
  const tasks = new FakeSheet('やること', [TASK_HEAD, ...taskRows], 8);
  const done = new FakeSheet('完了・やめたもの', [DONE_HEAD, ...(o.doneRows || [])], 7);
  const memo = new FakeSheet('思考メモ', [MEMO_HEAD]);
  const events = new FakeSheet('予定', [EVENT_HEAD]);
  const cal = o.cal || new FakeCalendar();
  const env = makeFakes({ book: new FakeBook([tasks, done, memo, events]), cal, activeUser: 'owner',
    props: { TOKEN_HMAC_KEY: 'k', TOKEN_PC: PC, TOKEN_PHONE: 'ph', SHEET_ID: 'x', SHEET_TASK_CAL_ON: 'x', SHEET_EVENT_CAL_ON: 'x' } });
  const g = loadGas(env.fakes);
  const call = (b) => plain(g.get('api')(Object.assign({ token: PC }, b)));
  const sync = () => plain(g.get('syncSheetToCalendar_')(false));
  return { tasks, done, memo, events, cal, env, g, call, sync };
}
const d = (n) => loadGas(makeFakes().fakes).get('addDays_')(today, n);

/* ===== B1：ID の重なり ===== */

test('B1：やることに同じ ID が2行あれば、完了を断る（どちらも消さない）', () => {
  const s = mk([row({ 'やること': 'A本物', 'ID': 'T005' }), row({ 'やること': 'Bコピー', 'ID': 'T005' }), row({ 'やること': 'C', 'ID': 'T006' })]);
  const r = s.call({ action: 'task_complete', id: 'T005', req_id: 'a' });
  assert.equal(r.ok, false);
  assert.match(r.error, /duplicate id/);
  assert.deepEqual(s.tasks.column('やること'), ['A本物', 'Bコピー', 'C']);
  assert.equal(s.done.column('ID').length, 0);
});

test('B1：写しは重なった ID の下の行に新しい番号を振り直し、カレンダーID を空にする（上の行を残す）', () => {
  const s = mk([row({ 'やること': 'A本物', 'ID': 'T005', 'カレンダーID': 'ev-a' }), row({ 'やること': 'Bコピー', 'ID': 't005', 'カレンダーID': 'ev-a' }),
    row({ 'やること': 'C', 'ID': 'T006' })], { doneRows: [['', '', '古い', '完了', '', '', '', '', 'T009', '']] });
  const r = s.sync();
  assert.equal(r.ids_renumbered, 1);
  assert.deepEqual(s.tasks.column('ID'), ['T005', 'T010', 'T006']);   // 完了タブの T009 も見て最大＋1
  assert.deepEqual(s.tasks.column('カレンダーID'), ['ev-a', '', '']);
  // 振り直したあとは、それぞれ完了にできる
  assert.equal(s.call({ action: 'task_complete', id: 'T010', req_id: 'b' }).ok, true);
  assert.deepEqual(s.done.column('やること'), ['古い', 'Bコピー']);
});

test('B1：完了タブに同じ ID で名前の違う行があれば、写さず消さずに断る', () => {
  const s = mk([row({ 'やること': '新しい課題', 'ID': 'T003' })], { doneRows: [[d(-3), '', '昔の課題', '完了', '', '', '', '', 'T003', '']] });
  const r = s.call({ action: 'task_complete', id: 'T003', req_id: 'c' });
  assert.equal(r.ok, false);
  assert.match(r.error, /already used/);
  assert.deepEqual(s.tasks.column('やること'), ['新しい課題']);
});

test('B1：完了タブに同じ ID・同じ名前があれば（前回の途中で止まった）、写さずに元の行を消して終える', () => {
  const s = mk([row({ 'やること': '課題', 'ID': 'T003' }), row({ 'やること': 'ほか', 'ID': 'T004' })],
    { doneRows: [[today, '', '課題', '完了', '', '', '', '', 'T003', '']] });
  const r = s.call({ action: 'task_complete', id: 'T003', req_id: 'c' });
  assert.equal(r.ok, true);
  assert.deepEqual(s.tasks.column('ID'), ['T004']);
  assert.equal(s.done.column('ID').length, 1);
});

/* ===== B2：作った後の失敗 ===== */

test('B2：通知の設定で失敗したら、作った予定を消し、止め具で次の回から作らない（増え続けない）', () => {
  const cal = new FakeCalendar();
  const orig = cal.createAllDayEvent.bind(cal);
  cal.createAllDayEvent = (t, dd, o) => { const ev = orig(t, dd, o); ev.addPopupReminder = () => { throw new Error('reminder failed'); }; return ev; };
  const s = mk([row({ 'やること': 'X', 'ID': 'T001', '締切日': d(5) })], { cal });
  const r1 = s.sync();
  assert.equal(r1.failed, 1);
  assert.equal(cal.events.length, 0);   // 作った予定は消した
  assert.ok(s.env.props.SHEET_SYNC_HALT);
  for (let i = 0; i < 3; i++) s.sync();
  assert.equal(cal.events.length, 0);
  assert.equal(s.sync().halted, true);
  // 持ち主が止め具を外すと、また動く（原因が直っていれば作れる）
  cal.createAllDayEvent = orig;
  s.g.get('sheetSyncResume')();
  assert.equal(s.env.props.SHEET_SYNC_HALT, undefined);
  s.sync();
  assert.equal(cal.events.length, 1);
});

test('B2：作った直後に印を付ける（印を付けたあとで止まっても、次の回はその予定を使う）', () => {
  const s = mk([row({ 'やること': 'X', 'ID': 'T001', '締切日': d(5) })]);
  s.tasks.beforeWrite = () => { throw new Error('書き戻しの途中で止まった'); };
  s.sync();
  assert.equal(s.cal.events.length, 1);
  assert.equal(s.cal.events[0].tags.fcsheet, 'T001');
  assert.equal(s.cal.events[0].tags.fcsheet_src, 'sync');
  s.g.get('sheetSyncResume')();
  s.sync();
  assert.equal(s.cal.events.length, 1);
  assert.equal(s.tasks.column('カレンダーID')[0], s.cal.events[0].id);
});

test('B2：1回に作る数と1日に作る数に上限があり、1日の上限に届いたら止め具をかける', () => {
  const rows = [];
  for (let i = 1; i <= 45; i++) rows.push(row({ 'やること': 'X' + i, 'ID': 'T' + String(i).padStart(3, '0'), '締切日': d(3) }));
  const s = mk(rows);
  const max = s.g.get('SHEET_SYNC_MAX_PER_RUN');
  const r = s.sync();
  assert.equal(r.created, max);
  assert.equal(r.left, 45 - max);
  s.env.props.SHEET_SYNC_COUNT = JSON.stringify({ date: today, n: s.g.get('SHEET_SYNC_MAX_PER_DAY') });
  const r2 = s.sync();
  assert.equal(r2.created, 0);
  assert.ok(s.env.props.SHEET_SYNC_HALT);
});

/* ===== B3：ほかの印の付いた予定 ===== */

test('B3：写しが自分で作っていない予定（印だけ同じ）を、そのやることの締切として使わない・【完了】を付けない', () => {
  const s = mk([row({ 'やること': '面談の準備', 'ID': 'T010', '締切日': d(30) })]);
  const other = s.cal.createEvent('【就活】一次面談', new Date(d(30) + 'T10:00:00+09:00'), new Date(d(30) + 'T11:00:00+09:00'));
  other.setTag('fcsheet', 'T010');   // 前の作りで照合のときに付いた印（写しが作ったものではない）
  s.sync();
  assert.notEqual(s.tasks.column('カレンダーID')[0], other.id);
  s.call({ action: 'task_complete', id: 'T010', req_id: 'z' });
  assert.equal(other.getTitle(), '【就活】一次面談');
});

test('B3：照合の確定は既存の予定に印を付けない（カレンダーID だけでつなぐ）', () => {
  const s = mk([row({ 'やること': 'ES提出', 'ID': 'T002', '締切日': d(3) })]);
  s.env.props.SHEET_TASK_CAL_ON = '';
  const ev = s.cal.createAllDayEvent('【就活・締切】ES提出', new Date(d(3) + 'T00:00:00+09:00'));
  s.g.get('sheetMatchPreview')();
  const tab = s.env.book.getSheetByName('照合候補');
  tab.data[1][0] = true;
  s.g.get('sheetMatchConfirm')();
  assert.equal(s.tasks.column('カレンダーID')[0], ev.id);
  assert.deepEqual(ev.tags, {});
});

/* ===== B4：処理の途中で人が並べ替える ===== */

test('B4：書き戻しの直前に人が並べ替えても、カレンダーID は正しいやることに入る', () => {
  const s = mk([row({ 'やること': 'A', 'ID': 'T001', '締切日': d(3) }), row({ 'やること': 'B', 'ID': 'T002' })]);
  s.cal.beforeCreate = () => s.tasks.swapRows(2, 3);   // 予定を作っている間に、人が並べ替える（T002 が上に来る）
  s.sync();
  const ev = s.cal.events.find((e) => e.tags.fcsheet === 'T001');
  const ids = s.tasks.column('ID'), cals = s.tasks.column('カレンダーID');
  assert.equal(cals[ids.indexOf('T001')], ev.id);
  assert.equal(cals[ids.indexOf('T002')], '');
});

test('B4：消す直前に人が並べ替えても、完了にした行だけを消す', () => {
  const s = mk([row({ 'やること': 'A', 'ID': 'T001' }), row({ 'やること': 'B', 'ID': 'T002' }), row({ 'やること': 'C', 'ID': 'T003' })]);
  s.done.beforeWrite = () => s.tasks.swapRows(3, 4);   // 完了タブに写している間に、人が T002 と T003 を入れ替える
  const r = s.call({ action: 'task_complete', id: 'T002', req_id: 'x' });
  assert.equal(r.ok, true);
  assert.deepEqual(s.tasks.column('ID').sort(), ['T001', 'T003']);
  assert.deepEqual(s.done.column('ID'), ['T002']);
});

test('B4：足す行の場所に人が書いていたら、そこには書かない', () => {
  const s = mk([row({ 'やること': 'A', 'ID': 'T001' })]);
  s.memo.afterRead = (sh) => { sh.data.push(['M001', '', '人が書いたメモ', '未振り分け', '', '']); };   // 読んだ直後に人が1行足す
  const r = s.call({ action: 'memo_add', text: '新しいメモ', req_id: 'm' });
  assert.equal(r.ok, true);
  assert.deepEqual(s.memo.column('メモ'), ['人が書いたメモ', '新しいメモ']);
});
