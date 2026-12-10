/**
 * 第3部（シートの切り替えと準備）を PC の合言葉の口で行う（2026-12-03）を、作りもののシート・カレンダー・ドライブで確かめる。
 * 口：sheet_prepare_tabs・sheet_self_check・sheet_triggers_install・sheet_triggers_remove・sheet_sync_resume・sheet_id_set
 */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { loadGas, makeFakes, FakeSheet, FakeBook } = require('./gas_env');

const PC = 'pc-test-token-0123456789';
const PHONE = 'phone-test-token';
const TASK_HEAD = ['状態', '区分', 'やること', '締切・日時', '次にやる一歩', '目安(分)', '実際(分)', '外れ度', '振り返り',
  'メモ', '出どころ', '締切日', '締切時刻', 'やる日', 'ID', 'やった時間(分)', 'カレンダーID'];
const DONE_HEAD = ['終わった日', '区分', 'やること', '結果', '目安(分)', '実際(分)', '外れ度', '振り返り'];
const MEMO_HEAD = ['ID', '書いた日時', 'メモ', '状態', '振り分けた日時', '行き先ID'];
const ID_COPY = 'c'.repeat(44);
const ID_REAL = 'r'.repeat(44);
const ID_OTHER = 'o'.repeat(44);
const ID_NOTAB = 'n'.repeat(44);
const plain = (v) => JSON.parse(JSON.stringify(v));

function makeBook(name, withTabs) {
  const sheets = withTabs === false ? [new FakeSheet('やること', [TASK_HEAD])] : [
    new FakeSheet('やること', [TASK_HEAD, ['未着手', '大学', '秘密のレポート', '', '', '', '', '', '', '', '', '2099-01-05', '', '', 'T001', '', '']], 8),
    new FakeSheet('完了・やめたもの', [DONE_HEAD], 7),
    new FakeSheet('思考メモ', [MEMO_HEAD, ['M001', '2026-11-01 10:00', '誰にも見せないメモ', '未振り分け', '', '']]),
  ];
  return new FakeBook(sheets, name);
}

function setup(opts) {
  const o = opts || {};
  const books = { [ID_COPY]: makeBook('やること（試し）'), [ID_REAL]: makeBook('やること'), [ID_OTHER]: makeBook('他人のシート'),
    [ID_NOTAB]: makeBook('タブ不足', false) };
  const env = makeFakes({
    books, triggerFail: o.triggerFail,
    files: Object.assign({ [ID_COPY]: { owner: 'owner' }, [ID_REAL]: { owner: 'owner' }, [ID_OTHER]: { owner: 'someone-else' },
      [ID_NOTAB]: { owner: 'owner' } }, o.files || {}),
    props: Object.assign({ TOKEN_HMAC_KEY: 'key', TOKEN_PC: PC, TOKEN_PHONE: PHONE, SHEET_ID: ID_COPY }, o.props || {}),
  });
  const g = loadGas(env.fakes);
  let n = 0;
  const call = (token, body) => plain(g.get('api')(Object.assign({ token, req_id: 'r' + (++n) }, body)));
  return { g, env, call, books };
}

const ACTIONS = ['sheet_prepare_tabs', 'sheet_self_check', 'sheet_triggers_install', 'sheet_triggers_remove',
  'sheet_sync_resume', 'sheet_id_set'];

test('スマホの合言葉では準備の口を呼べない（何も変えない）', () => {
  const s = setup({ props: { SHEET_SYNC_HALT: '{"at":"x","why":"y"}' } });
  for (const action of ACTIONS) {
    assert.equal(s.call(PHONE, { action, sheet_id: ID_REAL }).error, 'unknown action', action);
  }
  assert.equal(s.env.props.SHEET_ID, ID_COPY);
  assert.equal(s.env.triggers.length, 0);
  assert.ok(s.env.props.SHEET_SYNC_HALT);
  assert.equal(s.books[ID_COPY].getSheetByName('予定'), null);
});

test('sheet_id_set：確かめてから書く。返事に ID を入れない（名前と「設定済み」だけ）', () => {
  const s = setup();
  const r = s.call(PC, { action: 'sheet_id_set', sheet_id: ' ' + ID_REAL + ' ' });
  assert.equal(r.ok, true);
  assert.equal(r.sheet, '設定済み');
  assert.equal(r.name, 'やること');
  assert.equal(r.changed, true);
  assert.ok(!JSON.stringify(r).includes(ID_REAL));
  assert.equal(s.env.props.SHEET_ID, ID_REAL);
});

test('sheet_id_set：開けない・他人のシート・持ち主を確かめられない・タブが無い・形が違うときは書かない', () => {
  const s = setup({ files: { [ID_REAL]: {} } });   // ID_REAL は持ち主が分からない
  const cases = [['x'.repeat(44), /開けません/], [ID_OTHER, /持ち主/], [ID_REAL, /持ち主/], [ID_NOTAB, /タブがありません/],
    ['short', /形が違います/], ['a/b'.repeat(15), /形が違います/], ['', /形が違います/]];
  for (const [id, rx] of cases) {
    const r = s.call(PC, { action: 'sheet_id_set', sheet_id: id });
    assert.equal(r.ok, false, id);
    assert.match(r.error, rx, id);
    assert.ok(!r.error.includes(id) || id === '', id);   // エラーの文に ID を入れない
  }
  assert.equal(s.env.props.SHEET_ID, ID_COPY);
});

test('sheet_self_check：文の一覧を返し、やること・メモの中身・合言葉・シートの ID は返さない。何も書かない', () => {
  const s = setup();
  const before = s.books[ID_COPY].sheets.map((x) => x.writes);
  const r = s.call(PC, { action: 'sheet_self_check' });
  assert.equal(r.ok, true);
  assert.ok(Array.isArray(r.lines) && r.lines.length > 5);
  const text = JSON.stringify(r);
  assert.match(text, /自己点検/);
  for (const secret of ['秘密のレポート', '誰にも見せないメモ', PC, PHONE, ID_COPY, 'key']) {
    assert.ok(!text.includes(secret), secret);
  }
  assert.deepEqual(s.books[ID_COPY].sheets.map((x) => x.writes), before);
  assert.equal(r.summary.sheet_set, true);
  assert.equal(r.summary.sheet_name, 'やること（試し）');
  assert.equal(r.summary.triggers, 0);
});

test('sheet_self_check：SHEET_ID が無くても文を返す（開けないと書く）', () => {
  const s = setup({ props: { SHEET_ID: '' } });
  const r = s.call(PC, { action: 'sheet_self_check' });
  assert.equal(r.ok, true);
  assert.equal(r.summary.sheet_set, false);
  assert.match(r.lines.join('\n'), /シートを開けません/);
});

test('sheet_triggers_install：二重に作らない（何回呼んでも1つ）。remove で消える', () => {
  const s = setup();
  for (let i = 0; i < 3; i++) {
    const r = s.call(PC, { action: 'sheet_triggers_install' });
    assert.equal(r.ok, true);
    assert.equal(r.triggers, 1);
  }
  assert.equal(s.env.triggers.length, 1);
  assert.equal(s.env.triggers[0].fn, 'sheetSyncTrigger');
  assert.equal(s.env.triggers[0].every, 15);
  // 同じ req_id の二度送りは実行しない
  const again = plain(s.g.get('api')({ token: PC, action: 'sheet_triggers_install', req_id: 'same' }));
  const again2 = plain(s.g.get('api')({ token: PC, action: 'sheet_triggers_install', req_id: 'same' }));
  assert.equal(again.ok, true);
  assert.equal(again2.duplicate, true);
  assert.equal(s.env.triggers.length, 1);
  assert.equal(s.call(PC, { action: 'sheet_triggers_remove' }).removed, 1);
  assert.equal(s.env.triggers.length, 0);
});

test('sheet_triggers_install：持ち主として動いていると確かめられなければ作らない・作れなければエラー', () => {
  const s = setup({ files: { script: { owner: 'someone-else' } } });
  const r = s.call(PC, { action: 'sheet_triggers_install' });
  assert.equal(r.ok, false);
  assert.match(r.error, /sheetInstallTriggers/);
  assert.equal(s.env.triggers.length, 0);
  const f = setup({ triggerFail: true });
  const r2 = f.call(PC, { action: 'sheet_triggers_install' });
  assert.equal(r2.ok, false);
  // 次の手が分かる文（エディタで sheetInstallTriggers を実行する）
  for (const x of [r, r2]) assert.match(x.error, /エディタで sheetInstallTriggers を選んで「実行」してください/);
  assert.equal(f.env.triggers.length, 0);
});

test('sheet_sync_resume：止め具を外す。sheet_prepare_tabs：予定タブを作る', () => {
  const s = setup({ props: { SHEET_SYNC_HALT: JSON.stringify({ at: '2026-12-03 10:00', why: '予定を作れませんでした（T001）' }) } });
  const r = s.call(PC, { action: 'sheet_sync_resume' });
  assert.deepEqual([r.ok, r.was_halted], [true, true]);
  assert.equal(s.env.props.SHEET_SYNC_HALT, undefined);
  assert.equal(s.call(PC, { action: 'sheet_sync_resume' }).was_halted, false);
  const p = s.call(PC, { action: 'sheet_prepare_tabs' });
  assert.equal(p.ok, true);
  assert.notEqual(s.books[ID_COPY].getSheetByName('予定'), null);
});

test('エディタの関数は今までどおり（持ち主でなければ何もしない）', () => {
  const anon = setup();
  anon.g.get('sheetInstallTriggers')();
  anon.g.get('sheetSyncResume')();
  assert.equal(anon.env.triggers.length, 0);
  const owner = makeFakes({ activeUser: 'owner', props: { TOKEN_HMAC_KEY: 'key', TOKEN_PC: PC } });
  const g = loadGas(owner.fakes);
  g.get('sheetInstallTriggers')();
  g.get('sheetInstallTriggers')();
  assert.equal(owner.triggers.length, 1);
  g.get('sheetRemoveTriggers')();
  assert.equal(owner.triggers.length, 0);
});
