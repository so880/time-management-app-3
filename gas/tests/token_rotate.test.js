/**
 * PC の合言葉の入れ替え（token_rotate → token_confirm。2026-12-03）を作りものの Google の部品で確かめる。
 * 本物の Google には触れない。
 */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { loadGas, makeFakes } = require('./gas_env');

const OLD = 'pcOldToken0123456789abcdefABCDEF';
const PHONE = 'phone-test-token';
const WIDGET = 'widget-test-token';
const alnum = (c, n) => c.repeat(n);
const NEW = alnum('N', 30) + alnum('7', 34);   // 英数字 64 文字
const NEW2 = alnum('Q', 64);
const plain = (v) => JSON.parse(JSON.stringify(v));

function setup() {
  const env = makeFakes({ props: { TOKEN_HMAC_KEY: 'key', TOKEN_PC: OLD, TOKEN_PHONE: PHONE, TOKEN_WIDGET: WIDGET } });
  const g = loadGas(env.fakes);
  let now = 1_800_000_000_000;
  g.ctx.nowMs_ = () => now;
  const call = (token, body) => plain(g.get('api')(Object.assign({ token }, body)));
  return { g, env, call, advance: (ms) => { now += ms; } };
}

const listEvents = { action: 'list_events', range_start: '2026-12-03', range_end: '2026-12-04' };

test('入れ替え：置く → 古い値はまだ通る → 新しい値で確かめると確定し、古い値は通らない', () => {
  const s = setup();
  const r = s.call(OLD, { action: 'token_rotate', new_token: NEW });
  assert.equal(r.ok, true);
  assert.equal(r.pending, true);
  assert.equal(r.expires_sec, 600);
  assert.equal(s.env.props.TOKEN_PC, OLD);              // まだ変えない
  assert.equal(s.call(OLD, listEvents).ok, true);       // 古い値で今までの口が動く
  assert.equal(s.call(NEW, listEvents).error, 'unknown action');   // 新しい値は確かめにしか使えない
  const c = s.call(NEW, { action: 'token_confirm' });
  assert.deepEqual([c.ok, c.confirmed], [true, true]);
  assert.equal(s.env.props.TOKEN_PC, NEW);
  assert.equal(s.env.props.TOKEN_PC_NEXT, undefined);
  assert.match(s.call(OLD, listEvents).error, /^bad token/);   // 古い値はもう通らない
  assert.equal(s.call(NEW, listEvents).ok, true);
  // 確定の返事が届かず、本体がもう一度確かめても「確定済み」
  assert.equal(s.call(NEW, { action: 'token_confirm' }).already, true);
});

test('スマホ・小窓の合言葉では入れ替えも確かめもできない', () => {
  const s = setup();
  for (const t of [PHONE, WIDGET]) {
    assert.equal(s.call(t, { action: 'token_rotate', new_token: NEW }).error, 'unknown action');
    assert.equal(s.call(t, { action: 'token_confirm' }).error, 'unknown action');
  }
  assert.equal(s.env.props.TOKEN_PC_NEXT, undefined);
  assert.equal(s.env.props.TOKEN_PC, OLD);
});

test('短い・英数字でない・今の合言葉と同じ値は断る（何も書かない）', () => {
  const s = setup();
  for (const bad of ['', 'abc', alnum('a', 47), alnum('a', 63) + '-', alnum('a', 129), OLD, 'x'.repeat(60) + '!!!!', null]) {
    const r = s.call(OLD, { action: 'token_rotate', new_token: bad });
    assert.equal(r.ok, false, String(bad));
  }
  // 形は正しいが、今の合言葉（スマホ・小窓）と同じ
  s.env.props.TOKEN_PHONE = alnum('P', 50);
  assert.match(s.call(OLD, { action: 'token_rotate', new_token: alnum('P', 50) }).error, /differ/);
  s.env.props.TOKEN_PC = alnum('C', 50);
  assert.match(s.call(alnum('C', 50), { action: 'token_rotate', new_token: alnum('C', 50) }).error, /differ/);
  assert.equal(s.env.props.TOKEN_PC_NEXT, undefined);
});

test('確かめないまま10分たつと新しい値は無効（古い値のまま）', () => {
  const s = setup();
  s.call(OLD, { action: 'token_rotate', new_token: NEW });
  s.advance(10 * 60 * 1000);
  assert.match(s.call(NEW, { action: 'token_confirm' }).error, /^bad token/);
  assert.equal(s.env.props.TOKEN_PC, OLD);
  assert.equal(s.call(OLD, listEvents).ok, true);
});

test('二度押し：後から置いた値だけが確定できる（前の値は通らない）', () => {
  const s = setup();
  s.call(OLD, { action: 'token_rotate', new_token: NEW });
  s.call(OLD, { action: 'token_rotate', new_token: NEW2 });
  assert.match(s.call(NEW, { action: 'token_confirm' }).error, /^bad token/);
  assert.equal(s.call(NEW2, { action: 'token_confirm' }).confirmed, true);
  assert.equal(s.env.props.TOKEN_PC, NEW2);
});

test('入れ替えを始められるのは1時間に6回まで。違う合言葉の締め出し（1時間に20回）は今までどおり', () => {
  const s = setup();
  for (let i = 0; i < 6; i++) assert.equal(s.call(OLD, { action: 'token_rotate', new_token: alnum(String(i), 60) }).ok, true);
  assert.match(s.call(OLD, { action: 'token_rotate', new_token: NEW }).error, /too many token changes/);
  for (let i = 0; i < 20; i++) s.call('wrong-token', listEvents);
  assert.match(s.call(OLD, listEvents).error, /too many failed attempts/);
});

test('値はログにも返事にも出さない', () => {
  const s = setup();
  const r1 = s.call(OLD, { action: 'token_rotate', new_token: NEW });
  const r2 = s.call(NEW, { action: 'token_confirm' });
  const text = JSON.stringify([r1, r2]) + s.g.ctx.console.logs.join('\n');
  for (const v of [OLD, NEW]) assert.ok(!text.includes(v));
});

test('TOKEN_PC が未設定なら入れ替えられない（最初の1回は本人が手で入れる）', () => {
  const env = makeFakes({ props: { TOKEN_HMAC_KEY: 'key', TOKEN_PC: 'CHANGE_ME', TOKEN_PHONE: PHONE } });
  const g = loadGas(env.fakes);
  const r = plain(g.get('api')({ token: 'CHANGE_ME', action: 'token_rotate', new_token: NEW }));
  assert.match(r.error, /^bad token/);
  assert.equal(env.props.TOKEN_PC, 'CHANGE_ME');
});

test('確定が2本重なっても、後の1本は「確定済み」を返す（役を PC_NEXT と決めたあとで先の1本が確定した場合）', () => {
  const s = setup();
  s.call(OLD, { action: 'token_rotate', new_token: NEW });
  assert.equal(s.call(NEW, { action: 'token_confirm' }).confirmed, true);   // 先の1本（返事は本体に届かなかった）
  // 後の1本：dispatch_ が先の確定より前に役を PC_NEXT と決め、そのあと tokenConfirm_ に入った
  const r = plain(s.g.get('tokenConfirm_')({ token: NEW }, 'PC_NEXT'));
  assert.deepEqual([r.ok, r.confirmed, r.already], [true, true, true]);
  assert.equal(s.env.props.TOKEN_PC, NEW);
  // 今の値でも次の値でもない値は、ロックの中でも断る
  assert.match(plain(s.g.get('tokenConfirm_')({ token: alnum('Z', 64) }, 'PC_NEXT')).error, /^bad token/);
});
