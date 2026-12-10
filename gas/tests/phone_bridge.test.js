/**
 * スマホのページ ↔ PC の受け渡し（gas_bridge.gs の pc_stop・phone_sync・timer_state）を、作りものの環境で確かめる
 * （実行：node --test gas/tests/）。2026-12-01：停止の合図を失わない・2回実行させない・期限で捨てる・新旧の組み合わせ。
 */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { loadGas, makeFakes } = require('./gas_env');

const PC = 'pc-test-token-0123456789';
const PHONE = 'phone-test-token';

/** 作りもののドライブ（受け取り箱のファイル1つ）。reads で読んだ回数を数える */
function fakeDrive(initial) {
  const file = {
    content: JSON.stringify(initial || []),
    reads: 0,
    getBlob() { file.reads += 1; return { getDataAsString: () => file.content }; },
    setContent(c) { file.content = c; },
  };
  const iter = (x) => { let done = false; return { hasNext: () => !done, next: () => { done = true; return x; } }; };
  return {
    file,
    DriveApp: {
      getFoldersByName: () => iter({ getFilesByName: () => iter(file), createFile: () => file }),
      createFolder: () => ({ getFilesByName: () => iter(file), createFile: () => file }),
    },
  };
}

function setup(opts) {
  const o = opts || {};
  const f = makeFakes({ props: Object.assign({ TOKEN_HMAC_KEY: 'k', TOKEN_PC: PC, TOKEN_PHONE: PHONE }, o.props || {}) });
  const drive = fakeDrive(o.inbox);
  f.fakes.DriveApp = drive.DriveApp;
  const g = loadGas(f.fakes);
  const clock = { now: 1_800_000_000_000 };
  g.ctx.__clock = clock;
  vm.runInContext('nowMs_ = function () { return __clock.now; };', g.ctx);
  const api = g.get('api');
  const plain = (v) => JSON.parse(JSON.stringify(v));
  return {
    g, props: f.props, cache: f.cache, drive, clock,
    pc: (body) => plain(api(Object.assign({ token: PC, action: 'phone_sync' }, body || {}))),
    phone: (action, body) => plain(api(Object.assign({ token: PHONE, action: action }, body || {}))),
  };
}

const RUNNING = { running: true, task: '数学', started: 1_800_000_000_000 - 600_000, source: 'widget' };

test('停止の合図：PC が「実行した」と返すまで渡し続ける（返事が途中で失われても消えない）', () => {
  const t = setup();
  t.pc({ proto: 2, pc_timer: RUNNING });
  const s = t.phone('pc_stop');
  assert.equal(s.ok, true);
  assert.ok(s.id);
  const r1 = t.pc({ proto: 2, pc_timer: RUNNING });
  assert.equal(r1.cmd, 'pc_stop');
  assert.equal(r1.cmd_id, s.id);
  assert.equal(r1.proto, 2);
  // r1 の返事が PC に届かなかった（時間切れ）：次の phone_sync でも同じ番号で渡す
  const r2 = t.pc({ proto: 2, pc_timer: RUNNING });
  assert.equal(r2.cmd_id, s.id);
  // スマホには「待っている」と見える
  const st = t.phone('timer_state');
  assert.equal(st.running, true);
  assert.equal(st.source, 'pc');
  assert.equal(st.stop_requested, true);
  assert.deepEqual([st.cmd.id, st.cmd.state], [s.id, 'pending']);
  // PC が実行して受け取りを返したら消える
  const r3 = t.pc({ proto: 2, cmd_ack: s.id, pc_timer: { running: false, last_stop: { cmd_id: s.id, state: 'recorded', task: '数学', minutes: 10, credited: 8 } } });
  assert.equal(r3.cmd, '');
  const st2 = t.phone('timer_state');
  assert.equal(st2.running, false);
  assert.deepEqual([st2.cmd.id, st2.cmd.state], [s.id, 'done']);
  assert.deepEqual(st2.pc.last_stop, { cmd_id: s.id, state: 'recorded', task: '数学', minutes: 10, credited: 8 });
  assert.equal(t.pc({ proto: 2 }).cmd, '');
});

test('停止を2回押しても合図は1つ（同じ番号）', () => {
  const t = setup();
  const a = t.phone('pc_stop');
  const b = t.phone('pc_stop');
  assert.equal(a.id, b.id);
  assert.equal(b.already, true);
});

test('違う番号の受け取りでは消さない', () => {
  const t = setup();
  const s = t.phone('pc_stop');
  assert.equal(t.pc({ proto: 2, cmd_ack: 'other' }).cmd_id, s.id);
});

test('期限（3分）を過ぎた合図は渡さずに捨て、スマホに「期限切れ」と見せる', () => {
  const t = setup();
  const s = t.phone('pc_stop');
  t.clock.now += 3 * 60 * 1000;
  const st = t.phone('timer_state');   // PC が止まっていても、スマホが見たときに捨てる
  assert.deepEqual([st.cmd.id, st.cmd.state], [s.id, 'expired']);
  assert.equal(st.stop_requested, undefined);
  const r = t.pc({ proto: 2, pc_timer: RUNNING });
  assert.equal(r.cmd, '');
  assert.equal(t.props.pc_cmd, undefined);
  // 期限の直前に渡した合図を PC が実行していたら「実行した」に直す
  t.pc({ proto: 2, cmd_ack: s.id });
  assert.equal(t.phone('timer_state').cmd.state, 'done');
});

test('期限切れの後にもう一度押すと新しい合図になる', () => {
  const t = setup();
  const a = t.phone('pc_stop');
  t.clock.now += 4 * 60 * 1000;
  const b = t.phone('pc_stop');
  assert.notEqual(a.id, b.id);
  assert.equal(t.pc({ proto: 2 }).cmd_id, b.id);
});

test('古い PC（proto なし）には以前と同じく1回だけ渡して消す（次に始めた計測を止めないため）', () => {
  const t = setup();
  const s = t.phone('pc_stop');
  const r1 = t.pc({ pc_timer: RUNNING });
  assert.equal(r1.cmd, 'pc_stop');
  assert.equal(r1.cmd_id, s.id);
  assert.equal(t.pc({ pc_timer: RUNNING }).cmd, '');
  assert.equal(t.phone('timer_state').cmd.state, 'done');
});

test('古い版が置いた合図（文字の pc_stop）も番号を付けて渡す', () => {
  const t = setup({ props: { pc_cmd: 'pc_stop' } });
  const r = t.pc({ proto: 2 });
  assert.equal(r.cmd, 'pc_stop');
  assert.ok(r.cmd_id);
  assert.equal(t.pc({ proto: 2 }).cmd_id, r.cmd_id);
  t.pc({ proto: 2, cmd_ack: r.cmd_id });
  assert.equal(t.props.pc_cmd, undefined);
});

test('PC の計測の様子は CacheService に置き、3分より古ければ「計測中」と見せない。最後に来た時刻は返す', () => {
  const t = setup({ props: { pc_timer: '{"running":true}' } });
  t.pc({ proto: 2, pc_timer: RUNNING });
  assert.equal(t.props.pc_timer, undefined);   // 古い版のプロパティは片づける
  let st = t.phone('timer_state');
  assert.equal(st.running, true);
  assert.equal(st.task, '数学');
  assert.equal(st.pc_seen, t.clock.now);
  t.clock.now += 3 * 60 * 1000 + 1;
  st = t.phone('timer_state');
  assert.equal(st.running, false);
  assert.ok(st.now - st.pc_seen > 60000);   // スマホのページは「PC から届いていません」と出す
});

test('止めた結果（小窓で項目を選ぶ待ち・答え待ちの自動の計測）をスマホに渡す', () => {
  const t = setup();
  t.pc({ proto: 2, pc_timer: { running: false, awaiting: true, auto_pending: 2 } });
  const st = t.phone('timer_state');
  assert.deepEqual(st.pc, { awaiting: true, auto_pending: 2, last_stop: null });
});

test('スマホのタイマーが動いていても、PC とのやり取りの様子を返す', () => {
  const t = setup();
  t.phone('timer_start', { task: '単語' });
  t.pc({ proto: 2, pc_timer: { running: false, auto_pending: 1 } });
  const st = t.phone('timer_state');
  assert.equal(st.source, 'phone');
  assert.equal(st.pc.auto_pending, 1);
});

test('受け取り箱：PC が取り込み済みより新しい記録が無ければドライブを読まない', () => {
  const t = setup();
  // 記録の印（inbox_ts）がまだ無い（新しい版を貼る前の記録）ときは読む
  t.pc({ proto: 2, inbox_after: 0 });
  assert.equal(t.drive.file.reads, 1);
  t.phone('add', { type: 'money', amount: 100, category: '食費' });
  const ts = Number(t.props.inbox_ts);
  assert.ok(ts > 0);
  const r = t.pc({ proto: 2, inbox_after: 0 });
  assert.equal(r.inbox.length, 1);
  assert.equal(r.inbox_skipped, false);
  const before = t.drive.file.reads;
  const r2 = t.pc({ proto: 2, inbox_after: ts });
  assert.equal(r2.inbox_skipped, true);
  assert.deepEqual(r2.inbox, []);
  assert.equal(t.drive.file.reads, before);
  // inbox_after を送らない古い PC はいつも読む
  assert.equal(t.pc({}).inbox.length, 1);
});

test('スマホの合言葉では phone_sync を呼べない（PC の口のまま）。スマホの口は増やしていない', () => {
  const t = setup();
  assert.equal(t.phone('phone_sync').error, 'unknown action');
  const phoneActions = t.g.get('ROLE_ACTIONS').PHONE;
  assert.deepEqual(Array.from(phoneActions), ['get_choices', 'timer_start', 'timer_stop', 'timer_state', 'pc_stop', 'add']);
});

test('スクリプト プロパティは1回の phone_sync でまとめて読む（getProperty を呼ばない）', () => {
  const f = makeFakes({ props: { TOKEN_HMAC_KEY: 'k', TOKEN_PC: PC, TOKEN_PHONE: PHONE } });
  let single = 0, bulk = 0;
  const sp = f.fakes.PropertiesService.getScriptProperties();
  f.fakes.PropertiesService = {
    getScriptProperties: () => Object.assign({}, sp, {
      getProperty: (k) => { single += 1; return sp.getProperty(k); },
      getProperties: () => { bulk += 1; return sp.getProperties(); },
    }),
  };
  f.fakes.DriveApp = fakeDrive([]).DriveApp;
  const g = loadGas(f.fakes);
  g.get('api')({ token: PC, action: 'phone_sync', proto: 2, pc_timer: RUNNING });
  assert.equal(single, 0);
  assert.equal(bulk, 2);   // 合言葉の確かめで1回・phone_sync で1回
});

// ---- 統合（2026-12-01）：iPhone のタイマーの二重開始（B09）・PC の計測中は始めない（B07）・本体が止めた知らせ ----
test('iPhone のタイマーを2回始めても、先の開始時刻は消えない（2回目は断る）', () => {
  const t = setup();
  const a = t.phone('timer_start', { task: '単語' });
  assert.equal(a.ok, true);
  t.clock.now += 60_000;
  const b = t.phone('timer_start', { task: '文法' });
  assert.equal(b.ok, false);
  assert.match(b.error, /「単語」を計測中/);
  const st = t.phone('timer_state');
  assert.equal(st.task, '単語');
  assert.equal(st.started, a.started);
});

test('PC が計測中なら iPhone のタイマーは始めない（同じ時間を二重に数えない）。PC の様子が古ければ始められる', () => {
  const t = setup();
  t.pc({ proto: 2, pc_timer: RUNNING });
  const r = t.phone('timer_start', { task: '単語' });
  assert.equal(r.ok, false);
  assert.match(r.error, /PC で「数学」を計測中/);
  t.clock.now += 3 * 60 * 1000 + 1;   // PC から3分届いていない：計測中とは見なさない
  assert.equal(t.phone('timer_start', { task: '単語' }).ok, true);
});

test('本体が止めた知らせ（席を離れた）と止めた結果の内訳をスマホに渡す', () => {
  const t = setup();
  t.pc({ proto: 2, pc_timer: { running: false, auto_pending: 0,
    stopped_by: { reason: '席を離れた', at_hm: '10:05', task: '数学', counted: { measured_min: 5, credited_min: 4 } },
    last_stop: { cmd_id: 'c1', state: 'recorded', task: '数学', minutes: 205, credited: 6,
                 detail: '数えなかった内訳：カメラ停止 129分・席にいない 70分' } } });
  const st = t.phone('timer_state');
  assert.deepEqual(st.pc.stopped_by, { reason: '席を離れた', at_hm: '10:05', task: '数学', minutes: 5, credited: 4 });
  assert.equal(st.pc.last_stop.detail, '数えなかった内訳：カメラ停止 129分・席にいない 70分');
});

test('期限切れの合図への返事が遅れて届いても、待っている新しい合図は消さない（点検の指摘3）', () => {
  const t = setup();
  const a = t.phone('pc_stop');
  t.clock.now += 3 * 60 * 1000 + 1;
  t.phone('timer_state');                       // A は期限切れ
  const b = t.phone('pc_stop');                 // 新しい合図 B
  const r = t.pc({ proto: 2, pc_timer: RUNNING, cmd_ack: a.id });   // A の受け取りが遅れて届く
  assert.equal(r.cmd_id, b.id);                 // B はまだ渡す
  assert.ok(t.props.pc_cmd && JSON.parse(t.props.pc_cmd).id === b.id);
  const st = t.phone('timer_state');
  assert.deepEqual([st.cmd.id, st.cmd.state], [b.id, 'pending']);
  assert.equal(JSON.parse(t.props.pc_cmd_last).state, 'done');   // A は「実行した」に直す
});

test('スマホのページの読み直しは、計測中・停止の結果を待つ間だけ5秒、それ以外は10秒（点検の指摘4）', () => {
  const { loadGas, makeFakes } = require('./gas_env');
  const f = makeFakes({ props: {} });
  const g = loadGas(f.fakes);
  const page = vm.runInContext('PHONE_PAGE', g.ctx);
  const script = page.match(/<script>([\s\S]*?)<\/script>/)[1];
  new vm.Script(script);   // 構文が正しい
  const pick = new Function('timer', 'stopCmd', 'cmdState',
    script.match(/var STATE_POLL_FAST_MS[^\n]*\n\s*var STATE_POLL_IDLE_MS[^\n]*\n/)[0]
    + script.match(/function statePollMs\(\)\{[\s\S]*?\n {2}\}/)[0] + '\nreturn statePollMs();');
  assert.equal(pick({ running: true }, '', ''), 5000);
  assert.equal(pick({ running: false, cmd: { id: 'c1', state: 'pending' } }, 'c1'), 5000);
  assert.equal(pick({ running: false }, ''), 10000);
  assert.equal(pick(null, ''), 10000);
});
