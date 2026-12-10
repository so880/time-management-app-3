/**
 * gas/sheet_logic.gs（計算だけの関数）のテスト。実行：node --test gas/tests/
 * Google の部品は使わない（読み込みだけ全部の .gs をまとめて行い、文法の誤り・名前の重なりも確かめる）。
 */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { loadGas, makeFakes, gsFiles } = require('./gas_env');

const { get } = loadGas(makeFakes().fakes);
const plain = (v) => JSON.parse(JSON.stringify(v));   // vm の中で作った配列・オブジェクトを比べられる形にする

test('全部の .gs を1つの場所に読み込める（文法の誤り・ファイルどうしの名前の重なりがない）', () => {
  assert.ok(gsFiles().length >= 6);
  assert.equal(typeof get('runSheetAction_'), 'function');
});

test('計算だけのファイルは Google の部品に触らない', () => {
  const src = fs.readFileSync(path.resolve(__dirname, '..', 'sheet_logic.gs'), 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');   // コメントは除く
  for (const name of ['SpreadsheetApp', 'CalendarApp', 'Utilities', 'PropertiesService', 'LockService',
    'CacheService', 'Session', 'ScriptApp', 'DriveApp', 'Logger', 'console', 'new Date()', 'Date.now']) {
    assert.ok(!src.includes(name), name + ' が書かれています');
  }
});

test('日付・時刻をそろえる', () => {
  const normDate = get('normDate_'), normTime = get('normTime_');
  assert.equal(normDate('2026-12-05'), '2026-12-05');
  assert.equal(normDate('2026/12/5'), '2026-12-05');
  assert.equal(normDate('2026/12/05 0:00:00'), '2026-12-05');
  assert.equal(normDate('２０２６－１２－０５'), '2026-12-05');
  assert.equal(normDate('2026-02-30'), '');
  assert.equal(normDate('12/5'), '');
  assert.equal(normDate(''), '');
  assert.equal(normTime('9:00'), '09:00');
  assert.equal(normTime('23:59:00'), '23:59');
  assert.equal(normTime('24:00'), '');
  assert.equal(normTime('9時'), '');
});

test('年の無い日付・和文の日付・午前午後の時刻も読む', () => {
  const loose = get('normDateLoose_'), normDate = get('normDate_'), normTime = get('normTime_');
  assert.equal(normDate('2026年12月1日'), '2026-12-01');
  assert.equal(normDate('2026/12/05(土)'), '2026-12-05');
  assert.equal(loose('12/1', '2026-11-30'), '2026-12-01');
  assert.equal(loose('12月1日', '2026-11-30'), '2026-12-01');
  assert.equal(loose('1/15', '2026-11-30'), '2027-01-15');   // 半年以上前なら来年
  assert.equal(loose('11/20', '2026-11-30'), '2026-11-20');  // 少し前は今年（期限切れ）
  assert.equal(loose('2/30', '2026-11-30'), '');
  assert.equal(loose('あとで', '2026-11-30'), '');
  assert.equal(normTime('午後11:59'), '23:59');
  assert.equal(normTime('11:59 PM'), '23:59');
  assert.equal(normTime('午前12:30'), '00:30');
  assert.equal(normTime('13:00 PM'), '');
});

test('列の種類とバイト数', () => {
  const kind = get('colKind_');
  assert.equal(kind('締切日'), 'date');
  assert.equal(kind('締切時刻'), 'time');
  assert.equal(kind('目安（分）'), 'number');
  assert.equal(kind('了承'), 'bool');
  assert.equal(kind('メモ'), 'text');
  assert.equal(get('utf8Bytes_')('aあ😀'), 1 + 3 + 4);
  assert.equal(get('idKey_')(' ｔ００５ '), 'T005');
});

test('日数の計算は暦どおり（月末・うるう年・年をまたぐ）', () => {
  const diff = get('diffDays_'), add = get('addDays_');
  assert.equal(diff('2026-11-30', '2026-12-01'), 1);
  assert.equal(diff('2026-12-31', '2027-01-01'), 1);
  assert.equal(add('2028-02-28', 1), '2028-02-29');
  assert.equal(add('2027-03-31', 1), '2027-04-01');
  assert.equal(add('2026-12-01', -1), '2026-11-30');
});

test('締切の人が読む文字', () => {
  const label = get('deadlineLabel_');
  assert.equal(label('2026-12-05', '23:59'), '12/5(土) 23:59');
  assert.equal(label('2026-12-07', ''), '12/7(月)');
  assert.equal(label('', '10:00'), '');
});

test('分数を読む', () => {
  const p = get('parseMinutes_');
  assert.equal(p('90'), 90);
  assert.equal(p('９０分'), 90);
  assert.equal(p('1,200'), 1200);
  assert.equal(p(''), null);
  assert.equal(p('約30'), null);
  assert.equal(p(45), 45);
});

test('ID の採番：その種類の最大＋1、3桁、形の違うものは数えない', () => {
  const next = get('nextId_');
  assert.equal(next('T', ['T001', 'T039', 't012', 'X100', '', 'T03a']), 'T040');
  assert.equal(next('E', []), 'E001');
  assert.equal(next('M', ['M025']), 'M026');
  assert.equal(next('T', ['T999']), 'T1000');
  assert.equal(next('T', ['Ｔ００７']), 'T008');
});

test('見出しの対応：全角半角・空白の違いを吸収し、並びが変わっても列を引ける', () => {
  const map = get('headerMap_')(['ID', ' 目安（分） ', '状態', '外れ度', '状態']);
  assert.equal(get('colOf_')(map, '目安(分)'), 1);
  assert.equal(get('colOf_')(map, '状態'), 2);   // 同じ見出しが2つあれば最初の列
  assert.deepEqual(plain(get('missingHeaders_')(map, ['ID', '締切日', '状態'])), ['締切日']);
});

test('数式の列には書けない（数式が見つかった列・見出しが「外れ度」の列）', () => {
  const map = get('headerMap_')(['状態', '外れ度', 'メモ', '実際(分)']);
  const writable = get('writableCol_');
  assert.equal(writable('状態', [], map), true);
  assert.equal(writable('外れ度', [], map), false);
  assert.equal(writable('実際(分)', [3], map), false);
  assert.equal(writable('無い見出し', [], map), false);
  assert.deepEqual(plain(get('colRuns_')([5, 0, 1, 2, 4])), [[0, 1, 2], [4, 5]]);
});

test('3段の決め方', () => {
  const tier = get('tierOf_');
  const t = (o) => Object.assign({ id: 'T001', name: 'x', status: '未着手', due: '', due_time: '', do_date: '', estimate: null, done_min: 0 }, o);
  const today = '2026-12-01';
  assert.equal(tier(t({ do_date: today }), today, 90).tier, 1);
  assert.equal(tier(t({ due: today }), today, 90).tier, 1);
  assert.equal(tier(t({ due: '2026-11-20' }), today, 90).tier, 1);
  assert.equal(tier(t({ due: '2026-12-08' }), today, 90).tier, 2);   // 7日後
  assert.equal(tier(t({ due: '2026-12-09' }), today, 90).tier, 3);   // 8日後
  assert.equal(tier(t({}), today, 90).tier, 3);
  assert.equal(tier(t({ due: today, status: '完了' }), today, 90).tier, 0);
  // 1日あたりの必要時間：(600-0) ÷ (今日を含めて5日) = 120 > 90 → 1段目、今日の分 120
  const over = tier(t({ due: '2026-12-05', estimate: 600 }), today, 90);
  assert.equal(over.tier, 1);
  assert.equal(over.today_min, 120);
  assert.deepEqual(plain(over.reasons), ['必要時間が上限超え']);
  // やった時間を引く：(600-200) ÷ 5 = 80 ≤ 90 → 2段目
  assert.equal(tier(t({ due: '2026-12-05', estimate: 600, done_min: 200 }), today, 90).tier, 2);
  // ちょうど上限は超えていない
  assert.equal(tier(t({ due: '2026-12-05', estimate: 450 }), today, 90).tier, 2);
  // 上限を変えると変わる
  assert.equal(tier(t({ due: '2026-12-05', estimate: 450 }), today, 60).tier, 1);
  // 目安か締切日が空なら計算しない
  assert.equal(tier(t({ estimate: 10000 }), today, 90).tier, 3);
  // 今日の分は切り上げ：(100) ÷ 1日…ではなく、締切が今日は2択だけ（今日の分なし）
  const due = tier(t({ due: today, estimate: 1000 }), today, 90);
  assert.equal(due.tier, 1);
  assert.equal(due.today_min, null);
  // やる日が今日 ＋ 上限超え（締切は先）なら今日の分あり。端数は切り上げ
  const both = tier(t({ do_date: today, due: '2026-12-03', estimate: 280 }), today, 90);
  assert.equal(both.today_min, 94);
});

test('上限の分数をそろえる', () => {
  const cap = get('normCap_');
  assert.equal(cap(null), 90);
  assert.equal(cap('120'), 120);
  assert.equal(cap('5'), 90);
  assert.equal(cap('abc'), 90);
});

test('やることの行を読む（見出しの名前で）', () => {
  const task = get('taskFromRow_')({ 'ID': ' T005 ', 'やること': 'レポート', '状態': '進行中', '締切日': '2026/12/5',
    '締切時刻': '9:00', 'やる日': '', '目安(分)': '120', 'やった時間(分)': '', '区分': '大学' });
  assert.equal(task.id, 'T005');
  assert.equal(task.due, '2026-12-05');
  assert.equal(task.due_time, '09:00');
  assert.equal(task.estimate, 120);
  assert.equal(task.done_min, 0);
});

test('題名の頭の文字', () => {
  assert.deepEqual(plain(get('splitTitlePrefix_')('【大学】情報システム実験')), { category: '大学', name: '情報システム実験' });
  assert.deepEqual(plain(get('splitTitlePrefix_')('【就活・締切】ES')), { category: '就活', name: 'ES' });
  assert.deepEqual(plain(get('splitTitlePrefix_')('歯医者')), { category: '', name: '歯医者' });
  assert.equal(get('eventTitle_')('大学', '実験'), '【大学】実験');
  assert.equal(get('eventTitle_')('大学', '【面接関係】一次面接'), '【面接関係】一次面接');
  assert.equal(get('eventTitle_')('', '歯医者'), '歯医者');
  assert.equal(get('deadlineTitle_')('大学', 'レポート'), '【大学・締切】レポート');
  assert.equal(get('deadlineTitle_')('', 'レポート'), '【締切】レポート');
  assert.equal(get('deadlineTitle_')('大学', 'レポート', '23:59'), '【大学・締切】レポート（23:59）');
  assert.equal(get('doneTitle_')('【大学・締切】レポート', '2026-12-05'), '【完了 12/5】【大学・締切】レポート');
  assert.equal(get('doneTitle_')('【完了 12/5】【大学・締切】レポート', '2026-12-06'), '【完了 12/5】【大学・締切】レポート');
});

test('前日の通知の分数（締切の予定は終日なので、当日 0:00 から数える）', () => {
  const rm = get('remindMinutes_');
  assert.equal(rm('20:00'), 240);    // 前日 20:00 ＝ 当日 0:00 の 4時間前
  assert.equal(rm('09:00'), 900);
  assert.equal(rm('23:58'), 5);      // 公式の下限 5分
  assert.equal(rm(''), 240);         // 省略時は DEADLINE_REMIND_HM
});

test('取り込みから外す予定', () => {
  const skip = get('importSkipReason_');
  assert.notEqual(skip('【大学・締切】レポート'), '');
  assert.notEqual(skip('ES締切'), '');
  assert.notEqual(skip('【完了 12/1】面接'), '');
  assert.notEqual(skip('【提出完了】課題'), '');
  assert.notEqual(skip('【見送り】説明会'), '');
  assert.equal(skip('【大学】情報システム実験'), '');
  assert.equal(skip('説明会【完了】'), '');   // 頭でなければ外さない
});

test('照合の点数', () => {
  const score = get('matchScore_');
  assert.equal(score('レポート提出', '【大学・締切】レポート提出'), 100);
  assert.ok(score('ソフトウェア工学 レポート', '【締切】ソフトウェア工学レポート') >= 90);
  assert.ok(score('情報実験 第3回', '情報実験 第3回 レポート') >= 60);
  assert.ok(score('ES 提出（A社）', 'B社 一次面接') < 30);
  assert.equal(score('', 'x'), 0);
});

test('了承の印', () => {
  const ok = get('isApproved_');
  assert.equal(ok(true), true);
  assert.equal(ok('TRUE'), false);   // チェックボックスの true だけ（文字は了承とみなさない）
  assert.equal(ok('○'), false);
  assert.equal(ok('あとで'), false);
  assert.equal(ok(false), false);
  assert.equal(ok('FALSE'), false);
  assert.equal(ok(''), false);
  assert.equal(ok('×'), false);
});

test('受け取る値の守り', () => {
  assert.equal(get('cleanReqId_')('abc-123_X'), 'abc-123_X');
  assert.equal(get('cleanReqId_')('a b'), '');
  assert.equal(get('cleanReqId_')('x'.repeat(65)), '');
  assert.equal(get('safeCell_')('=IMPORTXML("x")'), "'=IMPORTXML(\"x\")");
  assert.equal(get('safeCell_')('ふつう'), 'ふつう');
  assert.equal(get('safeCell_')(12), 12);
  assert.equal(get('oneLine_')('a\nb', 10), 'a b');
});

test('ショートカットに出す文字', () => {
  const text = get('todayText_')('2026-12-01',
    [{ start: '', end: '', title: '【大学】休講' }, { start: '09:00', end: '10:30', title: '【大学】実験' }],
    [{ name: 'レポート', due: '2026-12-03', due_time: '', today_min: 94, pending_done: true }],
    []);
  assert.match(text, /12\/1\(火\) の予定/);
  assert.match(text, /09:00〜10:30 【大学】実験/);
  assert.match(text, /終日 【大学】休講/);
  assert.match(text, /・レポート（締切 12\/3） 今日の分 94分 ※スマホで完了済み/);
  assert.match(text, /今週締切\n（なし）/);
});
