/**
 * 第2段階（2026-12-03）：アプリがまとめて読む口 sheet_app_view と、書く口の expect_name（名前の確かめ）を確かめる。
 * 本物の Google には触れない（gas_env.js の作りもの）。
 */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { loadGas, makeFakes, FakeSheet, FakeBook, formatDate } = require('./gas_env');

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

/** 作りものの一式。opts.noEvents なら予定タブを作らない。props の読み取りの回数を数える */
function setup(opts) {
  const o = opts || {};
  const base = loadGas(makeFakes().fakes);
  const d = (n) => base.get('addDays_')(today, n);
  const tasks = new FakeSheet('やること', [TASK_HEAD,
    taskRow({ '状態': '未着手', '区分': '大学', 'やること': 'レポート', 'ID': 'T001', '締切日': d(0), 'カレンダーID': 'ev-a@google.com', 'やった時間(分)': 30 }),
    taskRow({ '状態': '進行中', '区分': '就活', 'やること': 'ES提出', 'ID': 't002', '締切日': d(3), '締切時刻': '23:59', '目安(分)': 600 }),
    taskRow({ '状態': '未着手', '区分': '生活', 'やること': '買い出し', 'ID': 'T003', '締切日': d(5) }),
    taskRow({ '状態': '未着手', '区分': '開発', 'やること': '設計メモ', 'ID': 'T004' }),
    taskRow({ '状態': '完了', '区分': '開発', 'やること': '終わったもの', 'ID': 'T005' }),
  ].concat(o.extraRows || []), 8);
  const done = new FakeSheet('完了・やめたもの', [DONE_HEAD], 7);
  const memo = new FakeSheet('思考メモ', [MEMO_HEAD,
    ['M001', '2026-11-01 10:00', '思いつき', '未振り分け', '', ''],
    ['M002', '2026-11-01 11:00', '済み', '残す', '', '']]);
  const sheets = [tasks, done, memo];
  if (!o.noEvents) {
    sheets.push(new FakeSheet('予定', [EVENT_HEAD,
      ['E001', d(0), '09:00', '10:30', '大学', '実験', '', '', '', 'ev-class@google.com'],
      ['E002', d(-30), '09:00', '10:00', '大学', '古い', '', '', '', ''],
      ['E003', d(10), '', '', '就活', '説明会', '', '', '', '']]));
  }
  const book = new FakeBook(sheets);
  const props = Object.assign({ TOKEN_HMAC_KEY: 'key', TOKEN_PC: PC, TOKEN_PHONE: PHONE, SHEET_ID: 'x' }, o.props || {});
  if (o.noSheetId) delete props.SHEET_ID;
  const env = makeFakes({ book, props });
  // プロパティを読んだ回数（getProperty・getProperties の呼び出し）を数える
  const counter = { reads: 0 };
  const inner = env.fakes.PropertiesService.getScriptProperties;
  env.fakes.PropertiesService = {
    getScriptProperties: () => {
      const p = inner();
      return Object.assign({}, p, {
        getProperty: (k) => { counter.reads++; return p.getProperty(k); },
        getProperties: () => { counter.reads++; return p.getProperties(); },
      });
    },
  };
  const g = loadGas(env.fakes);
  const call = (token, body) => plain(g.get('api')(Object.assign({ token }, body)));
  return { g, env, call, tasks, done, memo, d, counter };
}

test('sheet_app_view：完了でない全行・段・今日の分・カレンダーID・予定・版をまとめて返す', () => {
  const s = setup();
  const r = s.call(PC, { action: 'sheet_app_view' });
  assert.equal(r.ok, true);
  assert.equal(r.sheet_api, 2);
  assert.equal(r.version, s.g.get('SCRIPT_VERSION'));
  assert.equal(r.date, today);
  assert.equal(r.cap_min, 90);
  assert.deepEqual(r.tasks.map((t) => [t.id, t.tier]), [['T001', 1], ['T002', 1], ['T003', 2], ['T004', 3]]);
  assert.equal(r.tasks[0].cal_id, 'ev-a@google.com');
  assert.equal(r.tasks[1].today_min, 150);       // 600 ÷ 4日 = 150 > 上限 90
  assert.equal(r.tasks[1].id, 'T002');            // ID はそろえた形（小文字の t002 → T002）
  assert.equal(r.tasks.some((t) => t.id === 'T005'), false);   // 状態が完了の行は出さない
  assert.deepEqual(r.events.map((e) => e.id), ['E001', 'E003']);   // 7日前より古い予定は出さない
  assert.equal(r.events[0].cal_id, 'ev-class@google.com');
  assert.equal(r.memo_new, 1);
  assert.deepEqual(r.pending, []);
});

test('sheet_app_view はプロパティを dispatch_ の1回しか読まない（1日の上限を守る）', () => {
  const s = setup();
  s.counter.reads = 0;
  assert.equal(s.call(PC, { action: 'sheet_app_view' }).ok, true);
  assert.equal(s.counter.reads, 1);
});

test('sheet_app_view はスマホの合言葉では使えない', () => {
  const s = setup();
  assert.equal(s.call(PHONE, { action: 'sheet_app_view' }).error, 'unknown action');
});

test('SHEET_ID が無いときは code:not_set（版は返す）', () => {
  const s = setup({ noSheetId: true });
  const r = s.call(PC, { action: 'sheet_app_view' });
  assert.equal(r.ok, false);
  assert.equal(r.code, 'not_set');
  assert.equal(r.sheet_api, 2);
});

test('見出しが変えられたときは code:sheet とその見出し', () => {
  const s = setup();
  s.tasks.data[0][5] = '目安';   // 「目安(分)」を人が変えた
  const r = s.call(PC, { action: 'sheet_app_view' });
  assert.equal(r.ok, false);
  assert.equal(r.code, 'sheet');
  assert.match(r.error, /目安\(分\)/);
});

test('予定タブが無くても、やることは返す（events_error に理由）', () => {
  const s = setup({ noEvents: true });
  const r = s.call(PC, { action: 'sheet_app_view' });
  assert.equal(r.ok, true);
  assert.deepEqual(r.events, []);
  assert.match(r.events_error, /予定/);
  assert.equal(r.tasks.length, 4);
});

test('同じ ID が2行あると両方に dup の印', () => {
  const s = setup({ extraRows: [taskRow({ '状態': '未着手', '区分': '開発', 'やること': 'コピーした行', 'ID': 'T004' })] });
  const r = s.call(PC, { action: 'sheet_app_view' });
  const t4 = r.tasks.filter((t) => t.id === 'T004');
  assert.equal(t4.length, 2);
  assert.ok(t4.every((t) => t.dup));
  assert.equal(r.tasks.find((t) => t.id === 'T001').dup, false);
});

test('スマホで完了にした保留が pending と pending_done に出る', () => {
  const s = setup();
  assert.equal(s.call(PHONE, { action: 'task_complete', id: 'T003', req_id: 'p1' }).pending, true);
  const r = s.call(PC, { action: 'sheet_app_view' });
  assert.deepEqual(r.pending.map((p) => [p.id, p.name, p.exists]), [['T003', '買い出し', true]]);
  assert.equal(r.tasks.find((t) => t.id === 'T003').pending_done, true);
});

test('期間の指定：to が from より前・長すぎるときは断る', () => {
  const s = setup();
  assert.equal(s.call(PC, { action: 'sheet_app_view', from: s.d(5), to: s.d(0) }).ok, false);
  const r = s.call(PC, { action: 'sheet_app_view', from: s.d(-40), to: s.d(0) });
  assert.deepEqual(r.events.map((e) => e.id), ['E002', 'E001']);
});

test('expect_name：名前が違えば何も書かずに name mismatch（今の名前を返す）', () => {
  const s = setup();
  const before = s.tasks.writes;
  const a = s.call(PC, { action: 'task_add_minutes', id: 'T002', minutes: 25, expect_name: 'ES 提出（旧）', req_id: 'a1' });
  assert.equal(a.ok, false);
  assert.equal(a.error, 'name mismatch');
  assert.equal(a.name, 'ES提出');
  const c = s.call(PC, { action: 'task_complete', id: 'T002', minutes: 30, expect_name: '別のやること', req_id: 'c1' });
  assert.equal(c.error, 'name mismatch');
  assert.equal(s.tasks.writes, before);
  assert.equal(s.done.column('ID').length, 0);
  // 同じ名前なら書く（同じ req_id でも、断った依頼は覚えていないので書ける）
  const ok = s.call(PC, { action: 'task_add_minutes', id: 'T002', minutes: 25, expect_name: 'ES提出', req_id: 'a1' });
  assert.equal(ok.ok, true);
  assert.equal(ok.done_min, 25);
});

test('expect_name なしの古い呼び方は今までどおり書ける', () => {
  const s = setup();
  assert.equal(s.call(PC, { action: 'task_add_minutes', id: 'T002', minutes: 10, req_id: 'o1' }).done_min, 10);
  const c = s.call(PC, { action: 'task_complete', id: 'T004', minutes: 5, req_id: 'o2' });
  assert.equal(c.ok, true);
  assert.deepEqual(s.done.column('ID'), ['T004']);
});

test('PC の完了：同じ req_id の送り直し（返事が消えた）は二重に実行しない', () => {
  const s = setup();
  const a = s.call(PC, { action: 'task_complete', id: 'T004', minutes: 5, expect_name: '設計メモ', req_id: 'same' });
  const b = s.call(PC, { action: 'task_complete', id: 'T004', minutes: 5, expect_name: '設計メモ', req_id: 'same' });
  assert.equal(a.ok, true);
  assert.equal(b.duplicate, true);
  assert.deepEqual(s.done.column('ID'), ['T004']);
  // 別の req_id で2回目：もう完了のタブにある → already
  assert.equal(s.call(PC, { action: 'task_complete', id: 'T004', req_id: 'again' }).already, true);
});
