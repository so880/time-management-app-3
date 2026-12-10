/**
 * FocusCafe ↔ Google 連携ブリッジ（Google Apps Script）
 * 貼り方は docs/SETUP_GOOGLE_SYNC.md。合言葉の分け方（フェーズ0）とスプレッドシート連携（第1段階）の貼り直しは docs/SHEET_SETUP.md を参照。
 *
 * 役割：
 *  1. sync_events … アプリから送られた予定を専用カレンダー「FocusCafe」に反映
 *     （説明欄の fcid: タグ付きイベントだけを入れ替えるので、手動の予定は消えない）
 *  2. add … スマホ用ページからの記録（勉強・支出・予定）を受け取り箱に追記
 *     （PC が phone_sync で取りに来る：計測中5秒・ふだん10秒ごと。Gドライブ同期には依存しない）
 *  3. list_events … メインカレンダーの予定を読み取り専用で返す
 *     （アプリのカレンダー・今日タブに表示。アプリ側からは変更しない）
 *  4. timer_start / timer_stop / phone_sync … iPhone のタイマーを PC に即反映
 *  5. doGet … スマホ用ページ（URL を Safari で開くだけ。ショートカット不要）
 *  6. スプレッドシート連携（2026-11-30 第1段階。sheet_*.gs）… やること・予定・思考メモのシートを読み書きする口
 *     （sheet_api.gs）、シート → メインのカレンダーへの写し（sheet_calendar.gs）、本人がエディタで実行する
 *     準備・自己点検・取り込み・照合（sheet_setup.gs）、計算だけの関数（sheet_logic.gs）、シートの読み書きの道具（sheet_store.gs）。
 *     手順は docs/SHEET_SETUP.md。シートの ID はスクリプト プロパティ SHEET_ID に置く（コードに書かない）
 *
 * セキュリティ（2026-11-25 フェーズ0）：
 *  - Apps Script では、名前が「_」で終わらない関数は、ページの google.script.run から誰でも直接呼べる
 *    （合言葉の確かめを通らない）。そのため外から呼ぶ入口（doGet・doPost・api・handle）と、本人がエディタで実行する関数・
 *    トリガーの関数以外は、すべて名前の最後に「_」を付けている（非公開の関数）。新しく関数を足すときも「_」で終える。
 *    エディタ・トリガー用の関数（setup・sheet で始まる関数）は、最初に requireOwner_ で「持ち主がエディタかトリガーで
 *    実行している」ことを確かめ、違えば何もしない（backend/tests/test_gas_source.py が確かめる）
 *  - 合言葉はコードに書かない。スクリプト プロパティ（プロジェクトの設定 → スクリプト プロパティ）に置く：
 *      TOKEN_PC       … PC のアプリ用。最初の1回は、アプリに設定済みの合言葉と同じ値を本人が手で入れる（setup では作らない）。
 *                       2回目からは、アプリの「合言葉を新しくする」が token_rotate → token_confirm で入れ替える（誰も値を見ない。2026-12-03）
 *      TOKEN_PC_NEXT・TOKEN_PC_NEXT_AT … 入れ替えの途中の新しい値と、置いた時刻（10分で無効。token_confirm で TOKEN_PC へ移す）
 *      TOKEN_PHONE    … スマホ用ページ・iPhone のショートカット用（無ければ setup が作る）
 *      TOKEN_WIDGET   … 予約（今はどの操作も許可していない。無ければ setup が作る）
 *      TOKEN_HMAC_KEY … 合言葉を比べるときに使う鍵（無ければ setup が作る。誰にも渡さない）
 *  - 合言葉ごとにできる操作を決めている（ROLE_ACTIONS）。それ以外の操作は unknown action で断る
 *  - 合言葉・送られてきた中身はログに出さない
 */

const SCRIPT_VERSION = '2026-12-03b';  // 貼り直し・再デプロイが反映されたかの確認用（エラー文に出る）
const CAL_NAME = 'FocusCafe';
const FOLDER_NAME = 'FocusCafeSync';
const FILE_NAME = 'phone_inbox.json';

/** 合言葉ごとにできる操作（シート以外）。PC は backend/app/gcal_sync.py が送るもの、PHONE はスマホ用ページが使うもの。
 *  スプレッドシート連携の口は sheet_api.gs の sheetActionsFor_（PC＝SHEET_ACTION_NAMES、PHONE＝SHEET_PHONE_ACTIONS）。
 *  どちらも roleAllows_ が読む */
const ROLE_ACTIONS = {
  PC: ['sync_events', 'list_events', 'phone_sync', 'token_rotate', 'token_confirm'],
  PHONE: ['get_choices', 'timer_start', 'timer_stop', 'timer_state', 'pc_stop', 'add'],
  WIDGET: [],  // 予約（まだ何も許可しない）
  // 入れ替えの途中の新しい PC の合言葉（TOKEN_PC_NEXT）でできるのは、確かめ（＝確定）だけ
  PC_NEXT: ['token_confirm'],
};
const ROLE_PROPS = { PC: 'TOKEN_PC', PHONE: 'TOKEN_PHONE', WIDGET: 'TOKEN_WIDGET' };
const HMAC_KEY_PROP = 'TOKEN_HMAC_KEY';
/** 書き込みの操作（スマホ・小窓の合言葉は1時間に MAX_WRITES_PER_HOUR 回まで） */
const WRITE_ACTIONS = ['add', 'timer_start', 'timer_stop', 'pc_stop', 'memo_add', 'memo_route', 'task_complete'];
const MAX_WRITES_PER_HOUR = 60;
/** 送られてくる中身の大きさの上限（文字数）。PC は予定の一覧を送るので大きめ */
const MAX_BODY_CHARS = { PC: 500 * 1024, PHONE: 20 * 1024, WIDGET: 20 * 1024, PC_NEXT: 20 * 1024 };
/* PC の合言葉の入れ替え（2026-12-03）：
 *  1. PC（今の TOKEN_PC）が token_rotate で新しい値（本体が作った英数字 48〜128 文字）を送る → TOKEN_PC_NEXT に置く（TOKEN_PC はそのまま）
 *  2. PC が新しい値で token_confirm を呼ぶ → TOKEN_PC を新しい値にし、TOKEN_PC_NEXT を消す（この時点で古い値は通らない）
 *  途中で止まっても、どちらかの値で必ずつながる：確定の前は古い値、確定の後は新しい値（本体は新しい値を送る前に SQLite に残している）。
 *  確定されない新しい値は PC_NEXT_TTL_MS で無効（古い値と新しい値の両方が通るのは、この短い間だけ。新しい値は確かめにしか使えない）。
 *  値はログ・返事に出さない。比べ方は合言葉と同じ HMAC。失敗の回数の制限（MAX_FAILS_PER_HOUR）もそのまま */
const PC_NEXT_PROP = 'TOKEN_PC_NEXT';
const PC_NEXT_AT_PROP = 'TOKEN_PC_NEXT_AT';
const PC_NEXT_TTL_MS = 10 * 60 * 1000;
const NEW_TOKEN_RE = /^[A-Za-z0-9]{48,128}$/;
const MAX_ROTATIONS_PER_HOUR = 6;   // 1時間に入れ替えを始められる回数（漏れた合言葉で何度も入れ替えさせない）
/** 受け取る文字の長さの上限（超えた分は切り捨てる） */
const TEXT_LIMITS = { task: 100, title: 200, detail: 100, category: 50, note: 500, short: 20 };

function doPost(e) {
  const raw = (e && e.postData && typeof e.postData.contents === 'string') ? e.postData.contents : '';
  if (raw.length > MAX_BODY_CHARS.PC) {
    return out_({ ok: false, error: 'request too large (script ' + SCRIPT_VERSION + ')' });
  }
  let body;
  try {
    body = JSON.parse(raw);
  } catch (err) {
    return out_({ ok: false, error: 'invalid json' });
  }
  return out_(dispatch_(body, raw.length));
}

/** スマホ用ページ（google.script.run.api）の入口。中身の大きさは JSON にした長さで測る */
function api(body) {
  let size;
  try {
    size = JSON.stringify(body === undefined ? null : body).length;
  } catch (err) {
    return { ok: false, error: 'invalid request' };
  }
  if (size > MAX_BODY_CHARS.PC) {
    return { ok: false, error: 'request too large (script ' + SCRIPT_VERSION + ')' };
  }
  return dispatch_(body, size);
}

/** 古いスマホ用ページ（google.script.run.handle を呼ぶ版）が端末に残っていても動くように残す。中身は api と同じ */
function handle(body) {
  return api(body);
}

/** 最初に1回だけ、エディタで選んで実行する（再実行しても、すでにある値は変えない）。
 *  TOKEN_PHONE・TOKEN_WIDGET・TOKEN_HMAC_KEY が無ければ作る。TOKEN_PC は作らない（本人が手で入れる）。
 *  作った値はログにも戻り値にも出さない（スクリプト プロパティの画面で見る）。
 *  初回の実行で、カレンダー・ドライブの使用の許可を求められる */
function setup() {
  if (!requireOwner_()) return;
  const props = PropertiesService.getScriptProperties();
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    if (!props.getProperty(HMAC_KEY_PROP)) props.setProperty(HMAC_KEY_PROP, randomToken_(''));
    if (!props.getProperty(ROLE_PROPS.PHONE)) props.setProperty(ROLE_PROPS.PHONE, randomToken_('fcm_'));
    if (!props.getProperty(ROLE_PROPS.WIDGET)) props.setProperty(ROLE_PROPS.WIDGET, randomToken_('fcw_'));
  } finally {
    lock.releaseLock();
  }
  // 許可の確認のために、使うサービスに一度触れる（中身は読まない・ログに出さない）
  CalendarApp.getDefaultCalendar();
  DriveApp.getRootFolder();
  ScriptApp.getProjectTriggers();
  // 許可の画面で一部のチェックを外していたら、もう一度すべての許可を求める（公式：ScriptApp.requireAllScopes）
  if (typeof ScriptApp.requireAllScopes === 'function') ScriptApp.requireAllScopes(ScriptApp.AuthMode.FULL);
  Logger.log(pcTokenReady_(props.getProperty(ROLE_PROPS.PC))
    ? 'setup 完了：TOKEN_PC は設定済みです'
    : 'setup 完了：TOKEN_PC が未設定です。スクリプト プロパティに TOKEN_PC を追加してください（docs/SHEET_SETUP.md）');
}

/** エディタ・トリガー用の関数の最初に呼ぶ。持ち主がエディタで実行しているか、このプロジェクトのトリガーが呼んだときだけ true。
 *  ウェブアプリのページ（google.script.run）から匿名の相手が呼んだときは false（何もしない）。
 *  - エディタ：実行している人（getActiveUser）とスクリプトの権限の持ち主（getEffectiveUser）が同じ
 *    （「自分として実行」のウェブアプリでは、ほかの人の getActiveUser は空になる。公式の Session の説明）
 *  - トリガー：受け取った e.triggerUid が、このプロジェクトのトリガーの ID と同じ */
function requireOwner_(e) {
  try {
    if (e && e.triggerUid) {
      const uid = String(e.triggerUid);
      if (ScriptApp.getProjectTriggers().some(function (t) { return t.getUniqueId() === uid; })) return true;
    }
    const active = Session.getActiveUser().getEmail();
    const effective = Session.getEffectiveUser().getEmail();
    if (active && active === effective) return true;
  } catch (err) {
    // 確かめられないときは実行しない（安全側）
  }
  console.warn('持ち主の実行ではないため止めました');
  return false;
}

/** 合言葉の形：先頭の印 ＋ ランダムな43文字（UUID 2つから SHA-256 を作り、URL で使える base64 にして末尾の = を除く） */
function randomToken_(prefix) {
  const digest = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,
    Utilities.getUuid() + Utilities.getUuid(), Utilities.Charset.UTF_8);
  return prefix + Utilities.base64EncodeWebSafe(digest).replace(/=+$/, '');
}

function pcTokenReady_(value) {
  return typeof value === 'string' && value !== '' && value !== 'CHANGE_ME';
}

const MAX_FAILS_PER_HOUR = 20;  // 合言葉の総当たり対策：1時間に失敗がこれを超えたら以降は全部拒否

/* 締め出しについて（2026-11-08 見直し）：
 * 合言葉の違う要求が続くと、正しい合言葉も1時間受け付けない（総当たりで1時間に試せる回数を20回に抑えるため）。
 * 正しい合言葉だけ通すようにすると、締め出しの間も試し放題になり総当たりに弱くなるので、この形は変えない。
 * ただし、合言葉が空・入っていない要求（URL を知った機械的な巡回など）は「試した」に数えない
 * （空の合言葉は決して正しくないので、数えなくても総当たりへの強さは同じ。持ち主が巻き添えで締め出されにくくなる）。
 * TOKEN_PC が未設定（または 'CHANGE_ME'）のときは PC の操作を全部断る。このとき PC のアプリが数秒ごとに送ってくる
 * 要求を「試した」に数えると全員が締め出されるので、合言葉を比べる前に断る（数えない）。
 * ショートカットからの POST（doPost）と、スマホ用ページ（api）の両方がここを通る */
function dispatch_(body, size) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) body = {};
  const action = typeof body.action === 'string' ? body.action : '';
  // スクリプト プロパティはまとめて1回で読む（公式の getProperties。1日の読み書きの回数の上限 50,000 回を使いすぎないため。
  // PC は計測中5秒ごとに phone_sync を呼ぶ：2026-12-01）
  const all = PropertiesService.getScriptProperties().getProperties() || {};
  const key = all[HMAC_KEY_PROP] || '';
  if (!key) {
    return { ok: false, error: 'setup has not been run (script ' + SCRIPT_VERSION + ')' };
  }
  const pcToken = all[ROLE_PROPS.PC] || null;
  const pcReady = pcTokenReady_(pcToken);
  if (!pcReady && roleAllows_('PC', action) && !roleAllows_('PHONE', action)) {
    // 設定の状態を外に知らせないよう、合言葉が違うときと同じ文にする（「試した」には数えない）。
    // 未設定かどうかは、本人が setup・sheetSelfCheck の実行ログで確かめる（docs/SHEET_SETUP.md）
    return { ok: false, error: 'bad token (script ' + SCRIPT_VERSION + ')' };
  }
  const given = typeof body.token === 'string' ? body.token : '';
  if (!given) {
    return { ok: false, error: 'bad token (script ' + SCRIPT_VERSION + ')' };
  }
  const cache = CacheService.getScriptCache();
  const fails = Number(cache.get('token_fails') || 0);
  if (fails >= MAX_FAILS_PER_HOUR) {
    return { ok: false, error: 'too many failed attempts. try again later (script ' + SCRIPT_VERSION + ')' };
  }
  const role = roleOf_(given, key, {
    PC: pcReady ? pcToken : '',
    PHONE: all[ROLE_PROPS.PHONE] || '',
    WIDGET: all[ROLE_PROPS.WIDGET] || '',
    PC_NEXT: pcReady ? pcNextOf_(all, nowMs_()) : '',
  });
  if (!role) {
    cache.put('token_fails', String(fails + 1), 3600);
    // 合言葉が違う。どのバージョンが動いているかだけ返す（合言葉の長さやヒントは返さない）
    return { ok: false, error: 'bad token (script ' + SCRIPT_VERSION + ')' };
  }
  if (size > MAX_BODY_CHARS[role]) {
    return { ok: false, error: 'request too large (script ' + SCRIPT_VERSION + ')' };
  }
  if (!roleAllows_(role, action)) {
    return { ok: false, error: 'unknown action' };
  }
  if (role !== 'PC' && WRITE_ACTIONS.indexOf(action) >= 0 && !takeWriteQuota_(cache, role)) {
    return { ok: false, error: 'too many requests. try again later (script ' + SCRIPT_VERSION + ')' };
  }
  return runAction_(action, body, role, all);
}

/** その役（PC・PHONE・WIDGET）にその操作を許すか */
function roleAllows_(role, action) {
  return (ROLE_ACTIONS[role] || []).indexOf(action) >= 0 || sheetActionsFor_(role).indexOf(action) >= 0;
}

function runAction_(action, body, role, all) {
  const sheet = runSheetAction_(action, body, role, all);   // スプレッドシート連携の口（sheet_api.gs）。違えば null
  if (sheet) return sheet;
  if (action === 'sync_events') return syncEvents_(body);
  if (action === 'add') return appendItem_(body);
  if (action === 'get_choices') return readChoices_();
  if (action === 'list_events') return listEvents_(body);
  if (action === 'timer_start') return timerStart_(body);
  if (action === 'timer_stop') return timerStop_(body);
  if (action === 'timer_state') return timerState_();
  if (action === 'phone_sync') return phoneSync_(body);
  if (action === 'pc_stop') return pcStop_();
  if (action === 'token_rotate') return tokenRotate_(body);
  if (action === 'token_confirm') return tokenConfirm_(body, role);
  return { ok: false, error: 'unknown action' };
}

/** 送られた合言葉がどの役（PC・PHONE・WIDGET・PC_NEXT）のものかを返す。どれでもなければ ''。
 *  文字列をそのまま比べず、HMAC-SHA256 にしてから全部のバイトを比べる（一致した位置で早く終わらない）。
 *  途中で抜けないよう、4つとも必ず計算する */
function roleOf_(given, key, tokens) {
  const g = hmac_(given, key);
  let role = '';
  ['PC', 'PHONE', 'WIDGET', 'PC_NEXT'].forEach(function (r) {
    const t = tokens[r] || '';
    const same = sameBytes_(g, hmac_(t, key));
    if (same && t !== '' && role === '') role = r;
  });
  return role;
}

function hmac_(value, key) {
  return Utilities.computeHmacSha256Signature(value, key, Utilities.Charset.UTF_8);
}

/** 同じ長さのバイト列を、最後まで比べてから一致かどうかを返す */
function sameBytes_(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= (a[i] ^ b[i]);
  return diff === 0;
}

/** 入れ替えの途中の新しい PC の合言葉（置いてから PC_NEXT_TTL_MS の間だけ）。無い・古ければ '' */
function pcNextOf_(all, now) {
  const value = all[PC_NEXT_PROP] || '';
  const at = Number(all[PC_NEXT_AT_PROP] || 0);
  if (!value || !at || now < at || now - at >= PC_NEXT_TTL_MS) return '';
  return value;
}

/** token_rotate（PC の今の合言葉だけ）：新しい値を「次の合言葉」として置く。TOKEN_PC はまだ変えない。
 *  形（英数字 48〜128 文字）と、今の合言葉（PC・スマホ・小窓）と違うことを確かめる。値はログにも返事にも出さない */
function tokenRotate_(body) {
  const next = typeof body.new_token === 'string' ? body.new_token : '';
  if (!NEW_TOKEN_RE.test(next)) return { ok: false, error: 'new_token must be 48-128 letters or digits' };
  const props = PropertiesService.getScriptProperties();
  const cache = CacheService.getScriptCache();
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const all = props.getProperties() || {};
    const key = all[HMAC_KEY_PROP] || '';
    const h = hmac_(next, key);
    let same = false;
    [ROLE_PROPS.PC, ROLE_PROPS.PHONE, ROLE_PROPS.WIDGET].forEach(function (p) {
      const t = all[p] || '';
      if (sameBytes_(h, hmac_(t, key)) && t !== '') same = true;
    });
    if (same) return { ok: false, error: 'new_token must differ from the current tokens' };
    const k = 'rotations_' + Math.floor(nowMs_() / 3600000);
    const n = Number(cache.get(k) || 0);
    if (n >= MAX_ROTATIONS_PER_HOUR) {
      return { ok: false, error: 'too many token changes. try again later (script ' + SCRIPT_VERSION + ')' };
    }
    cache.put(k, String(n + 1), 3700);
    props.setProperty(PC_NEXT_PROP, next);
    props.setProperty(PC_NEXT_AT_PROP, String(nowMs_()));
    console.log('TOKEN_PC の入れ替えを始めました（確かめ待ち）');
    return { ok: true, pending: true, expires_sec: PC_NEXT_TTL_MS / 1000 };
  } finally {
    lock.releaseLock();
  }
}

/** token_confirm：新しい値（PC_NEXT）で呼ばれたら、TOKEN_PC をその値にして次の合言葉を消す（古い値はここで無効）。
 *  今の TOKEN_PC で呼ばれたら、すでに確定している（前の確定の返事が本体に届かなかったとき）ので confirmed を返す。
 *  確定が2本重なったとき（後の1本は役を PC_NEXT と決めたあと、先の1本の確定を待ってロックに入る）も、ロックの中で
 *  今の TOKEN_PC と比べて「確定済み」を返す（bad token を返すと、本体が途中の値を捨てて締め出されるため。2026-12-03 点検の指摘1） */
function tokenConfirm_(body, role) {
  if (role === 'PC') return { ok: true, confirmed: true, already: true };
  const props = PropertiesService.getScriptProperties();
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    // ロックの中で読み直す（同時に別の入れ替えが置き換えていないか）
    const all = props.getProperties() || {};
    const key = all[HMAC_KEY_PROP] || '';
    const next = pcNextOf_(all, nowMs_());
    const given = typeof body.token === 'string' ? body.token : '';
    const g = hmac_(given, key);
    const current = all[ROLE_PROPS.PC] || '';
    // 一定時間の比べ方（HMAC のバイトを最後まで比べる）。2つとも必ず計算する
    const isCurrent = sameBytes_(g, hmac_(current, key)) && current !== '' && given !== '';
    const isNext = sameBytes_(g, hmac_(next, key)) && next !== '' && given !== '';
    if (isCurrent) return { ok: true, confirmed: true, already: true };
    if (!isNext) {
      return { ok: false, error: 'bad token (script ' + SCRIPT_VERSION + ')' };
    }
    props.setProperty(ROLE_PROPS.PC, next);
    props.deleteProperty(PC_NEXT_PROP);
    props.deleteProperty(PC_NEXT_AT_PROP);
    console.log('TOKEN_PC を入れ替えました');
    return { ok: true, confirmed: true };
  } finally {
    lock.releaseLock();
  }
}

/** 書き込みの回数を数える（役ごと・1時間ごと）。上限に達していれば false */
function takeWriteQuota_(cache, role) {
  const k = 'writes_' + role + '_' + Math.floor(Date.now() / 3600000);
  const n = Number(cache.get(k) || 0);
  if (n >= MAX_WRITES_PER_HOUR) return false;
  cache.put(k, String(n + 1), 3700);
  return true;
}

/** 文字にして、上限の長さで切る */
function clip_(value, max) {
  return String(value === undefined || value === null ? '' : value).slice(0, max);
}

/* ===== スマホ用ページ（ショートカットを作らなくても使える） =====
 * ウェブアプリの URL を iPhone の Safari で開くだけ。合言葉（TOKEN_PHONE）を1回入れると端末に記憶される。
 * 合言葉が断られたとき（違う・PC 用の合言葉など）は、記憶を消して入力欄をもう一度出す。
 * できること：タイマーのスタート/ストップ（選択肢は PC の小窓と同じ）、習慣の状態を見る（完了／着手）と「やった」のメモ、
 * 支出・予定の追加。習慣の完了は PC のタイマーの今日の合計が規定時間に達したときだけ（ここで押しても完了にならない）。
 * Safari の共有 →「ホーム画面に追加」でアプリのように使える。 */
function doGet(e) {
  // セキュリティ：URL に合言葉を付ける方式は廃止（ブラウザ履歴に残るため）。初回に画面で入力する
  return HtmlService.createHtmlOutput(PHONE_PAGE)
    .setTitle('Focus & Cafe')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1, maximum-scale=1');
}

const PHONE_PAGE = `<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8">
<style>
  :root{--sp:cubic-bezier(.34,1.56,.64,1);--ease:cubic-bezier(.22,1,.36,1)}
  *{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
  body{margin:0;background:#000;color:#f2f4f7;font-family:-apple-system,"Hiragino Sans",sans-serif;padding:0 14px 40px;min-height:100vh}
  .caption{color:#9aa0a8;font-size:.85rem}
  /* ===== ダイナミックアイランド ===== */
  .island-wrap{position:sticky;top:0;z-index:50;padding:10px 0 6px;display:flex;justify-content:center;background:linear-gradient(#000 70%,transparent)}
  .island{background:#0b0b0d;color:#fff;border-radius:999px;padding:10px 18px;min-width:150px;max-width:100%;display:flex;align-items:center;justify-content:center;gap:10px;
    box-shadow:0 8px 30px rgba(0,0,0,.6),inset 0 0 0 1px rgba(255,255,255,.08);
    transition:min-width .55s var(--sp),padding .55s var(--sp),border-radius .55s var(--sp),transform .35s var(--sp);cursor:pointer;user-select:none;text-align:center}
  .island:active{transform:scale(.96)}
  .island.run{min-width:290px;padding:12px 22px}
  .island.busy{min-width:220px;padding:12px 22px}
  .island .dot{width:10px;height:10px;border-radius:50%;background:#34C759;box-shadow:0 0 12px #34C759;animation:pulse 1.4s ease-in-out infinite}
  .island.busy .dot{background:#FF9F0A;box-shadow:0 0 12px #FF9F0A;animation:spin1 .9s linear infinite;border-radius:3px}
  .island .t{font-weight:700;font-size:1rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:200px}
  .island .e{font-variant-numeric:tabular-nums;color:#34C759;font-weight:800;font-size:1.05rem}
  @keyframes pulse{0%,100%{transform:scale(1);opacity:1}50%{transform:scale(.7);opacity:.6}}
  @keyframes spin1{to{transform:rotate(360deg)}}
  /* ===== 3つの大ボタン ===== */
  .big{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:6px;width:100%;
    background:#151519;color:#fff;border:1px solid rgba(255,255,255,.08);border-radius:24px;padding:22px 16px;margin:12px 0;
    font-size:1.25rem;font-weight:800;transition:transform .35s var(--sp),background .2s;text-align:center}
  .big:active{transform:scale(.95)}
  .big .ic{font-size:2.2rem;line-height:1}
  .big .sub{font-size:.85rem;color:#9aa0a8;font-weight:500}
  .big.start{background:linear-gradient(135deg,#1d2a1f,#0f1a12);border-color:rgba(52,199,89,.45)}
  .big.stop{background:linear-gradient(135deg,#3a1414,#1d0c0c);border-color:rgba(255,69,58,.5)}
  /* ===== 習慣チェック ===== */
  .habits{background:#151519;border:1px solid rgba(255,255,255,.08);border-radius:24px;padding:14px 16px;margin:12px 0}
  .habits h2{font-size:.95rem;margin:0 0 6px;color:#9aa0a8;font-weight:600}
  .hrow{display:flex;align-items:center;gap:14px;padding:12px 4px;border-bottom:1px solid rgba(255,255,255,.06)}
  .hrow:last-child{border-bottom:0}
  .chk{width:30px;height:30px;border-radius:50%;border:2px solid rgba(255,255,255,.3);display:flex;align-items:center;justify-content:center;flex:none;
    transition:background .3s,border-color .3s,transform .5s var(--sp);font-size:1rem}
  .hrow.on .chk{background:#34C759;border-color:#34C759;transform:scale(1.15)}
  .hrow.half .chk{border-color:#FF9F0A;color:#FF9F0A}
  .hrow .name{flex:1;font-size:1.05rem;transition:opacity .3s}
  .hrow.on .name{opacity:.45;text-decoration:line-through}
  .hrow .tm{color:#9aa0a8;font-size:.85rem;font-variant-numeric:tabular-nums}
  .hrow:active .chk{transform:scale(.85)}
  /* ===== シート（下から出る） ===== */
  .scrim{position:fixed;inset:0;background:rgba(0,0,0,.55);opacity:0;pointer-events:none;transition:opacity .35s;z-index:80}
  .scrim.on{opacity:1;pointer-events:auto}
  .sheet{position:fixed;left:0;right:0;bottom:0;background:#151519;border-radius:28px 28px 0 0;padding:10px 16px 34px;max-height:82vh;overflow:auto;z-index:90;
    transform:translateY(110%);transition:transform .6s var(--sp);box-shadow:0 -10px 40px rgba(0,0,0,.6)}
  .sheet.on{transform:translateY(0)}
  .grab{width:44px;height:5px;border-radius:3px;background:rgba(255,255,255,.25);margin:0 auto 12px}
  .sheet h3{margin:6px 0 10px;font-size:1.1rem}
  .opt{display:block;width:100%;background:#22232a;color:#fff;border:1px solid rgba(255,255,255,.08);border-radius:16px;padding:14px;font-size:1rem;margin:8px 0;text-align:left;transition:transform .3s var(--sp)}
  .opt:active{transform:scale(.97)}
  .opt .tm{color:#9aa0a8;font-size:.85rem;margin-left:8px}
  .sec{color:#9aa0a8;font-size:.8rem;margin:14px 0 2px;letter-spacing:.06em}
  input{width:100%;background:#0e0e11;color:#fff;border:1px solid rgba(255,255,255,.14);border-radius:14px;padding:14px;font-size:1.05rem;margin:6px 0}
  .row{display:flex;gap:8px}.row>*{flex:1}
  .go{display:block;width:100%;background:#f2f4f7;color:#111;border:0;border-radius:16px;padding:16px;font-size:1.05rem;font-weight:800;margin-top:10px;transition:transform .3s var(--sp)}
  .go:active{transform:scale(.96)}
  .msg{text-align:center;color:#FF9F0A;min-height:1.3em;font-size:.9rem;margin:4px 0 8px;transition:opacity .3s}
  .pcnote{background:#1d1a10;border:1px solid rgba(255,159,10,.35);color:#ffd28a;border-radius:16px;padding:10px 14px;font-size:.9rem;margin:6px 0 4px;line-height:1.5}
  .pcnote:empty{display:none}
  .island.off .dot{background:#FF453A;box-shadow:0 0 12px #FF453A;animation:none}
  /* 処理中のロック：全体に触れなくする */
  body.busy .big,body.busy .habits,body.busy .sheet,body.busy .mini{pointer-events:none;filter:saturate(.6)}
  #login{margin-top:30vh}
  /* 右上の再読み込み */
  .reload{position:fixed;top:12px;right:12px;z-index:60;width:40px;height:40px;border-radius:50%;background:#151519;color:#fff;border:1px solid rgba(255,255,255,.12);font-size:1.2rem;display:flex;align-items:center;justify-content:center;transition:transform .35s var(--sp)}
  .reload:active{transform:scale(.88)}
  .reload.spin{animation:spin1 .8s linear infinite}
  /* 小さめのボタン（予定・課題を見る） */
  .mini{display:block;width:100%;background:#151519;color:#fff;border:1px solid rgba(255,255,255,.08);border-radius:18px;padding:14px;font-size:1rem;font-weight:700;margin:12px 0;transition:transform .3s var(--sp)}
  .mini:active{transform:scale(.97)}
  /* 予定・課題シートの行 */
  .li{display:flex;gap:10px;align-items:baseline;padding:10px 2px;border-bottom:1px solid rgba(255,255,255,.06)}
  .li:last-child{border-bottom:0}
  .li .w{flex:none;min-width:88px;color:#9aa0a8;font-size:.85rem;font-variant-numeric:tabular-nums}
  .li .n{flex:1}
  .li.done .n{opacity:.45;text-decoration:line-through}
  .li .hot{color:#FF453A;font-weight:700}
  /* 計測中の全画面 */
  .full{position:fixed;inset:0;z-index:120;background:radial-gradient(circle at 50% 35%,#0f2414,#000 70%);display:flex;flex-direction:column;align-items:center;justify-content:center;padding:30px 20px;text-align:center;
    opacity:0;pointer-events:none;transform:scale(1.05);transition:opacity .4s var(--ease),transform .6s var(--sp)}
  .full.on{opacity:1;pointer-events:auto;transform:scale(1)}
  .full .fsrc{color:#9aa0a8;font-size:.9rem;margin-bottom:10px}
  .full .ftask{font-size:1.35rem;font-weight:800;max-width:100%;word-break:break-all}
  .full .ftime{font-size:4.6rem;font-weight:800;color:#34C759;font-variant-numeric:tabular-nums;margin:26px 0 34px;letter-spacing:.02em}
  .full .fstop{width:170px;height:170px;border-radius:50%;background:#FF453A;color:#fff;border:0;font-size:1.4rem;font-weight:800;box-shadow:0 10px 40px rgba(255,69,58,.45);transition:transform .35s var(--sp)}
  .full .fstop:active{transform:scale(.92)}
  .full .fnote{color:#9aa0a8;font-size:.85rem;margin-top:16px;min-height:1.2em}
  .full .fmin{margin-top:26px;background:transparent;color:#9aa0a8;border:1px solid rgba(255,255,255,.18);border-radius:999px;padding:10px 20px;font-size:.95rem}
  /* 処理中の全画面（何も押せない） */
  .load{position:fixed;inset:0;z-index:200;background:rgba(0,0,0,.82);display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px;opacity:0;pointer-events:none;transition:opacity .25s}
  .load.on{opacity:1;pointer-events:auto}
  .load .sp{width:54px;height:54px;border-radius:50%;border:5px solid rgba(255,255,255,.15);border-top-color:#fff;animation:spin1 .8s linear infinite}
  .load .lt{font-size:1.05rem;font-weight:700}
</style></head><body>
<div class="island-wrap"><div id="island" class="island" onclick="islandTap()"><span class="dot" id="dot" style="display:none"></span><span class="t" id="isText">停止中</span><span class="e" id="isTime"></span></div></div>
<button class="reload" id="reload" onclick="manualReload()" aria-label="再読み込み">⟳</button>
<div class="msg" id="msg"></div>
<div class="pcnote" id="pcNote"></div>

<div class="full" id="full">
  <div class="fsrc" id="fSrc">📱 スマホで計測中</div>
  <div class="ftask" id="fTask"></div>
  <div class="ftime" id="fTime">0:00</div>
  <button class="fstop" onclick="stopTimer()">■ ストップ</button>
  <div class="fnote" id="fNote"></div>
  <div class="fnote" id="fPc"></div>
  <button class="fmin" onclick="hideFull()">ほかの操作をする</button>
</div>
<div class="load" id="load"><div class="sp"></div><div class="lt" id="loadText">処理しています…</div></div>

<div id="login" style="display:none">
  <div class="caption" style="text-align:center;margin-bottom:8px">スマホ用の合言葉（スクリプト プロパティの TOKEN_PHONE）を入れてください。この端末に記憶されます。</div>
  <input id="tok" type="password" placeholder="合言葉">
  <button class="go" onclick="saveTok()">保存して開く</button>
</div>

<div id="app" style="display:none">
  <button id="btnStart" class="big start" onclick="openStart()"><span class="ic">▶</span>スタート<span class="sub">何をやるか選んでタイマー開始</span></button>
  <button id="btnStop" class="big stop" onclick="stopTimer()" style="display:none"><span class="ic">■</span>ストップ<span class="sub" id="stopSub">記録して終了</span></button>
  <button class="big" onclick="openSheet('money')"><span class="ic">💸</span>支出<span class="sub">金額を記録</span></button>
  <button class="big" onclick="openSheet('event')"><span class="ic">📌</span>予定<span class="sub">カレンダーに追加</span></button>
  <button class="mini" onclick="openSheet('plan')">📋 今日の予定・必須・ルーレット項目を見る</button>
  <div class="habits"><h2>今日の習慣</h2><div class="caption" style="margin-bottom:4px">完了は PC のタイマーの今日の合計で決まります。ここで押すと「やった」のメモだけ残ります</div><div id="habits"><div class="caption">読み込み中…</div></div></div>
  <div class="caption" style="text-align:center;margin-top:16px"><a href="#" onclick="try{localStorage.removeItem('fc_tok')}catch(e){};location.reload();return false;" style="color:#666">合言葉を入れ直す</a></div>
</div>

<div class="scrim" id="scrim" onclick="closeSheet()"></div>
<div class="sheet" id="sheet"><div class="grab"></div><div id="sheetBody"></div></div>

<script>
  var TOK = '';
  try { TOK = localStorage.getItem('fc_tok') || ''; } catch (e) {}
  var choices = null, timer = null, tick = null, busyN = 0, fullN = 0, sheetKind = null;
  var fullHidden = false, lastTimerKey = '', loadedDate = '';
  /* 通信の様子：lastOk＝最後に状態を読めた時刻（この端末の時計）、offline＝最後の読み込みが失敗した。
     stopCmd＝このページから送った停止の合図の番号（PC が実行したか・期限切れかを見る） */
  var lastOk = 0, offline = false, stateBusy = false, stopCmd = '';
  // 画面が見えている間、状態（timer_state）を読み直す間隔：計測中・このページから送った停止の結果を待つ間は5秒、
  // それ以外は10秒（Apps Script のプロパティの読み取りの回数を減らす。2026-12-01 点検の指摘4）
  var STATE_POLL_FAST_MS = 5000;
  var STATE_POLL_IDLE_MS = 10000;
  var lastStateAt = 0;
  function statePollMs(){
    var waiting = !!(stopCmd && timer && timer.cmd && timer.cmd.id === stopCmd && timer.cmd.state === 'pending');
    return (timer && timer.running) || waiting ? STATE_POLL_FAST_MS : STATE_POLL_IDLE_MS;
  }
  function $(id){ return document.getElementById(id); }
  function esc(s){ return String(s).replace(/[&<>"]/g, function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
  function msg(t){ $('msg').textContent = t || ''; }
  function todayStr(){ var d = new Date(); return d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0'); }
  var LABEL = { timer_start: '開始しています', timer_stop: '記録しています', pc_stop: 'PC に送っています', add: '送信しています', get_choices: '読み込み中', timer_state: '確認中' };
  function hm(ms){ var d = new Date(ms); return d.getHours() + '時' + String(d.getMinutes()).padStart(2,'0') + '分'; }
  /* 読み込み中（アイランドだけで表示。ボタンは押せなくする） */
  function setBusy(on, text){
    busyN += on ? 1 : -1; if (busyN < 0) busyN = 0;
    document.body.classList.toggle('busy', busyN > 0);
    $('reload').classList.toggle('spin', busyN > 0);
    if (busyN > 0) { $('island').classList.add('busy'); $('dot').style.display = ''; $('isText').textContent = (text || '処理中') + '…'; $('isTime').textContent = ''; }
    else renderIsland();
  }
  /* 書き込み中（全画面で何も押せなくする）。終わるまで holdFull / releaseFull で挟む */
  function holdFull(text){ fullN += 1; $('loadText').textContent = (text || '処理しています') + '…'; $('load').classList.add('on'); }
  function releaseFull(){ fullN -= 1; if (fullN <= 0) { fullN = 0; $('load').classList.remove('on'); } }
  /* quiet=true は裏での再読み込み（表示を変えない） */
  function call(body, cb, fail, quiet){
    body.token = TOK;
    if (!quiet) setBusy(true, LABEL[body.action]);
    google.script.run
      .withSuccessHandler(function(r){ if (!quiet) setBusy(false); cb(r || {}); })
      .withFailureHandler(function(e){ if (!quiet) setBusy(false); if (!quiet) msg('エラー: ' + e.message); if (fail) fail(e); })
      .api(body);
  }
  /* 合言葉が断られたとき（違う・PC 用の合言葉・以前の1つだけの合言葉）は、記憶を消して入力欄を出す */
  function forgetTok(text){ try { localStorage.removeItem('fc_tok'); } catch (e) {} TOK = ''; boot(); msg(text); }
  function saveTok(){ TOK = $('tok').value.trim(); try { localStorage.setItem('fc_tok', TOK); } catch (e) {} boot(); }
  function boot(){
    if (!TOK) { $('login').style.display = 'block'; $('app').style.display = 'none'; return; }
    $('login').style.display = 'none'; $('app').style.display = 'block';
    refresh();
  }
  /* 状態と一覧を読み直す。done は2つとも終わったら呼ぶ */
  function refresh(done, quiet){
    var left = 2;
    var fin = function(){ left -= 1; if (left === 0 && done) done(); };
    readState(fin, quiet);
    call({action:'get_choices'}, function(r){
      if (!r.ok) { $('habits').innerHTML = '<div class="caption">選択肢がまだありません（' + esc(r.error || '') + '）</div>'; choices = {must:[],habits:[],roulette:[]}; fin(); return; }
      choices = r; loadedDate = todayStr(); renderHabits();
      if (sheetKind === 'plan') openSheet('plan');
      fin();
    }, fin, quiet);
  }
  /* 計測の状態を読む。読めない・Apps Script がエラーのときは「通信できていません」にして、古い「計測中」を出し続けない */
  function readState(done, quiet){
    stateBusy = true;
    call({action:'timer_state'}, function(r){
      stateBusy = false;
      if (!r.ok) {
        if (/bad token|unknown action/.test(r.error || '')) { forgetTok('合言葉が違います。スマホ用の合言葉（TOKEN_PHONE）を入れ直してください'); }
        else { if (!quiet) msg(r.error || ''); offline = true; renderIsland(); }
        if (done) done(); return;
      }
      timer = r; lastOk = Date.now(); offline = false; renderIsland(); if (done) done();
    }, function(){ stateBusy = false; offline = true; renderIsland(); if (done) done(); }, quiet);
  }
  function manualReload(){ if (busyN > 0 || fullN > 0) return; msg(''); refresh(); }
  /* 画面に戻ってきたとき・日付が変わったとき・1分ごとに、裏で一覧も読み直す */
  function quietRefresh(){ if (!TOK || busyN > 0 || fullN > 0 || document.visibilityState !== 'visible') return; refresh(null, true); }
  document.addEventListener('visibilitychange', function(){ if (document.visibilityState === 'visible') quietRefresh(); });
  window.addEventListener('pageshow', function(ev){ if (ev.persisted) quietRefresh(); });
  setInterval(function(){ if (loadedDate && loadedDate !== todayStr()) msg('日付が変わりました'); quietRefresh(); }, 60000);
  /* 状態だけは statePollMs ごと（画面が見えている間。計測中5秒・それ以外10秒）。5秒ごとに見て、間隔が来たら読む */
  setInterval(function(){
    if (!TOK || stateBusy || busyN > 0 || fullN > 0 || document.visibilityState !== 'visible') return;
    if (Date.now() - lastStateAt < statePollMs() - 500) return;
    lastStateAt = Date.now();
    readState(null, true);
  }, STATE_POLL_FAST_MS);
  /* ---- アイランドと全画面タイマー ---- */
  function fmtElapsed(s){ var h = Math.floor(s/3600), m = Math.floor((s%3600)/60), x = s%60; return (h > 0 ? h + ':' + String(m).padStart(2,'0') : String(m)) + ':' + String(x).padStart(2,'0'); }
  function renderIsland(){
    if (tick) { clearInterval(tick); tick = null; }
    var il = $('island'); il.classList.remove('busy'); il.classList.remove('off');
    renderPcNote();
    if (offline) {
      // 通信できていない：計測中かどうか分からないので、経過も「計測中」も出さない
      lastTimerKey = '';
      il.classList.remove('run'); il.classList.add('off'); $('dot').style.display = '';
      $('isText').textContent = '⚠ 通信できていません'; $('isTime').textContent = '';
      $('btnStart').style.display = ''; $('btnStop').style.display = 'none';
      $('full').classList.remove('on');
      return;
    }
    if (timer && timer.running) {
      var pc = timer.source === 'pc';
      var key = (timer.source || '') + '|' + timer.started;
      if (key !== lastTimerKey) { lastTimerKey = key; fullHidden = false; if (!timer.stop_requested) stopCmd = ''; }  // 新しく始まった計測は全画面で出す
      il.classList.add('run'); $('dot').style.display = '';
      $('isText').textContent = (pc ? '🖥 ' : '') + timer.task;
      var started = timer.started;
      var upd = function(){ var s = Math.max(0, Math.floor((Date.now() - started) / 1000)); var f = fmtElapsed(s); $('isTime').textContent = f; $('fTime').textContent = f; };
      upd(); tick = setInterval(upd, 1000);
      $('btnStart').style.display = 'none'; $('btnStop').style.display = '';
      var note = pc ? (timer.stop_requested ? '停止をPCに送信済み（ふつう10秒以内）' : 'PC の計測を止めて記録') : '記録して終了';
      $('stopSub').textContent = note;
      $('fSrc').textContent = pc ? '🖥 PC で計測中' : '📱 スマホで計測中';
      $('fTask').textContent = timer.task || '';
      $('fNote').textContent = pc && timer.stop_requested ? '停止を PC に送信済みです（ふつう10秒以内に止まります）' : '';
      $('fPc').textContent = $('pcNote').textContent;
      $('full').classList.toggle('on', !fullHidden);
    } else {
      lastTimerKey = '';
      il.classList.remove('run'); $('dot').style.display = 'none';
      $('isText').textContent = '停止中'; $('isTime').textContent = '';
      $('btnStart').style.display = ''; $('btnStop').style.display = 'none';
      $('full').classList.remove('on');
    }
  }
  function hideFull(){ fullHidden = true; $('full').classList.remove('on'); }
  /* PC とのやり取りの知らせ（通信・停止の合図の結果・PC で答えるもの）。文は pcNoteLines が作る */
  function renderPcNote(){ $('pcNote').innerHTML = pcNoteLines().map(esc).join('<br>'); }
  function pcNoteLines(){
    var out = [];
    if (offline) { out.push('通信できていません。最後に確かめたのは ' + (lastOk ? hm(lastOk) : '（まだ一度も確かめていません）')); return out; }
    if (!timer) return out;
    var pc = timer.pc || {}, cmd = timer.cmd, ls = pc.last_stop || null;
    var mine = !!(stopCmd && ls && ls.cmd_id === stopCmd);
    if (stopCmd && cmd && cmd.id === stopCmd) {
      if (cmd.state === 'pending') out.push('停止を送りました。PC が受け取るのを待っています（ふつう10秒以内）');
      else if (cmd.state === 'expired') out.push('停止の合図は PC に届かず、3分で取り消しました。PC の計測は止まっていません。PC が動いているか確かめてください');
      else if (mine) out.push(stopResultText(ls));
      else out.push('PC が受け取りました。記録を待っています');
    }
    if (pc.stopped_by && !timer.running && !(mine && ls.state === 'already')) out.push(stoppedByText(pc.stopped_by));
    if (pc.awaiting && !(mine && ls.state === 'awaiting')) out.push('PC の小窓で項目を選ぶまで記録されません。PC で選んでください');
    if (pc.auto_pending > 0 && !(mine && ls.state === 'pending_auto')) out.push('自動の計測 ' + pc.auto_pending + ' 件は、PC で答えるまで数えません（今日中）');
    var age = (timer.now || 0) - (timer.pc_seen || 0);
    if (timer.pc_seen && age > 60000) out.push('PC から ' + hm(Date.now() - age) + ' 以降届いていません（PC が止まっている・眠っている・ネットが切れている）');
    return out;
  }
  /* 本体が止めた（席を離れた等）：「席を離れたので 10:05 で止めました「数学」：計測 5分／数えた 4分」 */
  function stoppedByText(sb){
    var t = sb.task ? '「' + sb.task + '」' : '';
    return sb.reason + 'ので ' + sb.at_hm + ' で止めました' + t + '：計測 ' + sb.minutes + '分／数えた ' + sb.credited + '分';
  }
  function stopResultText(ls){
    var t = ls.task ? '「' + ls.task + '」' : '';
    if (ls.state === 'recorded') return '止めました' + t + '：計測 ' + ls.minutes + '分／数えた ' + ls.credited + '分' + (ls.detail ? '。' + ls.detail : '');
    if (ls.state === 'already') return '停止が届く前に、PC が止めていました（' + stoppedByText(ls) + '）';
    if (ls.state === 'awaiting') return '止めました。PC の小窓で項目を選ぶまで記録されません。PC で選んでください';
    if (ls.state === 'pending_auto') return '自動の計測を止めました。PC で答えるまで数えません（今日中）';
    if (ls.state === 'auto_dropped') return '自動の計測を止めました（短かったため数えません）';
    if (ls.state === 'none') return 'PC は計測していませんでした';
    if (ls.state === 'no_record') return '止めました' + t + '。記録はありません（1分未満など）';
    return 'PC が止めています…';
  }
  function islandTap(){
    if (busyN > 0 || fullN > 0) return;
    if (timer && timer.running) { fullHidden = false; $('full').classList.add('on'); }
    else openStart();
  }
  /* ---- 習慣チェック ---- */
  function renderHabits(){
    // 表示は全部の習慣（habits_all）。habits は「何をやる？」の選択肢で、記録だけの習慣だけ（習慣は PC の前で始める決まり）
    var hs = (choices && (choices.habits_all || choices.habits)) || [];
    if (!hs.length) { $('habits').innerHTML = '<div class="caption">今日の習慣はありません</div>'; return; }
    var h = '';
    hs.forEach(function(x){
      // 完了（✓）・着手（◐。完了ではない）・まだ。状態は PC が送ったもの（ここでは変えない）
      var cls = x.done ? ' on' : x.started ? ' half' : '';
      var mark = x.done ? '✓' : x.started ? '◐' : '';
      var tm = (x.start ? esc(x.start) + '〜' + esc(x.end) : '自由枠') + (x.started ? '・着手' : '');
      h += '<div class="hrow' + cls + '" data-t="' + esc(x.title) + '" onclick="toggleHabit(this)"><div class="chk">' + mark + '</div><div class="name">' + esc(x.title) + '</div><div class="tm">' + tm + '</div></div>';
    });
    $('habits').innerHTML = h;
  }
  // 押すと「やった」のメモを PC に送るだけ（参考の記録）。習慣の完了は PC のタイマーの今日の合計で決まるので、印は変えない
  function toggleHabit(el){
    if (busyN > 0 || fullN > 0 || el.classList.contains('on')) return;
    var title = el.dataset.t;
    holdFull('送信しています');
    call({action:'add', type:'habit_done', title:title}, function(r){
      releaseFull();
      if (r.ok) { msg('「' + title + '」をやったとメモしました（完了は PC のタイマーの今日の合計で決まります）'); }
      else { msg(r.error); }
    }, function(){ releaseFull(); });
  }
  /* ---- シート ---- */
  function leftLabel(n){ if (n === null || n === undefined) return ''; if (n < 0) return '<span class="hot">期限切れ</span>'; if (n === 0) return '<span class="hot">今日</span>'; if (n === 1) return '<span class="hot">明日</span>'; return 'あと' + n + '日'; }
  function planHtml(){
    var c = choices || {};
    var b = '<h3>📋 今日の予定・必須・ルーレット項目</h3>';
    var mustAll = c.must_all || (c.must || []).map(function(t){ return {title:t, done:false}; });
    b += '<div class="sec">🔴 今日の必須</div>';
    if (!mustAll.length) b += '<div class="caption">なし</div>';
    mustAll.forEach(function(m){ b += '<div class="li' + (m.done ? ' done' : '') + '"><span class="w">' + (m.done ? '✓ 完了' : '○ 未完了') + '</span><span class="n">' + esc(m.title) + '</span></div>'; });
    var evs = c.events || [];
    var t = todayStr();
    b += '<div class="sec">📅 今日・明日の予定</div>';
    if (!evs.length) b += '<div class="caption">なし</div>';
    evs.forEach(function(e){
      var day = e.date === t ? '今日' : '明日';
      var tm = e.start ? (e.start + (e.end ? '〜' + e.end : '')) : '終日';
      b += '<div class="li' + (e.done ? ' done' : '') + '"><span class="w">' + day + ' ' + esc(tm) + '</span><span class="n">' + esc(e.title) + (e.google ? ' <span class="caption">G</span>' : '') + '</span></div>';
    });
    var due = c.due || [];
    b += '<div class="sec">⏰ 期限のあるルーレット項目</div>';
    if (!due.length) b += '<div class="caption">なし</div>';
    due.forEach(function(a){ b += '<div class="li"><span class="w">' + leftLabel(a.left) + '</span><span class="n">' + esc(a.icon || '') + ' ' + esc(a.title) + ' <span class="caption">' + esc(a.progress) + '%</span></span></div>'; });
    b += '<div class="caption" style="margin-top:12px;text-align:center">PC 側の内容（' + esc(c.updated || '不明') + ' 時点）</div>';
    return b;
  }
  function openSheet(kind){
    if (busyN > 0 && kind !== 'plan') return;
    if (fullN > 0) return;
    sheetKind = kind; var b = '';
    if (kind === 'start') {
      var c = choices || {must:[],habits:[],roulette:[]};
      b += '<h3>▶ 何をやる？</h3>';
      var sec = function(label, arr, key){ if (!arr || !arr.length) return; b += '<div class="sec">' + label + '</div>'; arr.forEach(function(x){ var t = key ? x[key] : x; var extra = key ? '<span class="tm">' + esc(x.start) + '〜' + esc(x.end) + '</span>' : ''; b += '<button class="opt" onclick="startTimer(this.dataset.t)" data-t="' + esc(t) + '">' + esc(t) + extra + '</button>'; }); };
      sec('🔴 今日の必須', c.must); sec('🔁 記録だけの習慣', (c.habits || []).filter(function(x){ return !x.done; }), 'title'); sec('🎲 ルーレット項目', c.roulette);
      b += '<div class="caption">習慣のタイマーは PC の前で始めてください（スマホで習慣を計測しても記録されません）</div>';
      b += '<div class="sec">自由入力</div><input id="free" placeholder="例：レポートの下書き"><button class="go" onclick="startFree()">▶ 開始</button>';
    } else if (kind === 'plan') {
      b += planHtml();
    } else if (kind === 'money') {
      b += '<h3>💸 支出を記録</h3><input id="mAmt" type="number" inputmode="numeric" placeholder="金額（円）"><input id="mCat" placeholder="カテゴリ（例：食費）"><input id="mDet" placeholder="何に使った？（空でもOK）"><button class="go" onclick="addMoney()">記録する</button>';
    } else {
      var ds = todayStr();
      b += '<h3>📌 予定を追加</h3><input id="eTitle" placeholder="予定の名前"><div class="row"><input id="eDate" type="date" value="' + ds + '"><input id="eEnd" type="date" value="' + ds + '"></div><div class="row"><input id="eStart" type="time" value="12:00"><input id="eEndT" type="time" value="13:00"></div><button class="go" onclick="addEvent()">追加する</button>';
    }
    $('sheetBody').innerHTML = b;
    $('scrim').classList.add('on'); $('sheet').classList.add('on');
  }
  function openStart(){ openSheet('start'); }
  function startFree(){ startTimer($('free').value); }
  function closeSheet(){ $('scrim').classList.remove('on'); $('sheet').classList.remove('on'); sheetKind = null; }
  /* ---- 動作（書き込みは全画面ロード中にして、結果を読み直すまで操作させない） ---- */
  function startTimer(task){
    task = (task || '').trim(); if (!task) { msg('何をやるか選んでください'); return; }
    if (timer && timer.running) { msg('計測中です。先にストップしてください'); return; }
    closeSheet();
    holdFull('開始しています');
    call({action:'timer_start', task:task}, function(r){
      if (r.ok) { msg('開始しました'); refresh(releaseFull); } else { releaseFull(); msg(r.error); }
    }, releaseFull);
  }
  function stopTimer(){
    if (busyN > 0 || fullN > 0) return;
    if (timer && timer.source === 'pc') {
      if (timer.stop_requested) { msg('送信済みです。PC 側の反映を待っています'); return; }
      holdFull('PC に停止を送っています');
      call({action:'pc_stop'}, function(r){
        if (r.ok && r.id) stopCmd = r.id;
        msg(r.ok ? 'PC に停止を送りました（ふつう10秒以内に止まります）' : r.error);
        refresh(releaseFull);
      }, releaseFull);
      return;
    }
    holdFull('記録しています');
    call({action:'timer_stop'}, function(r){
      if (r.ok) { msg(r.minutes + ' 分を記録しました'); refresh(releaseFull); } else { releaseFull(); msg(r.error); }
    }, releaseFull);
  }
  function addMoney(){
    var amt = Number($('mAmt').value); if (!(amt > 0)) { msg('金額を入れてください'); return; }
    var body = {action:'add', type:'money', amount:amt, category:$('mCat').value, detail:$('mDet').value};
    closeSheet(); holdFull('送信しています');
    call(body, function(r){ releaseFull(); msg(r.ok ? '支出を送りました' : r.error); }, releaseFull);
  }
  function addEvent(){
    var t = $('eTitle').value.trim(), d = $('eDate').value; if (!t || !d) { msg('名前と日付を入れてください'); return; }
    var body = {action:'add', type:'event', title:t, date:d, endDate:$('eEnd').value || d, start:$('eStart').value, end:$('eEndT').value};
    closeSheet(); holdFull('送信しています');
    call(body, function(r){ releaseFull(); msg(r.ok ? '予定を送りました' : r.error); }, releaseFull);
  }
  boot();
</script></body></html>`;

/* ===== iPhone のタイマー（スタート/ストップを PC 側に即反映する） =====
 * スタート: { action:'timer_start', task }  → 実行中の状態を保存（PC が読む）
 * ストップ: { action:'timer_stop' }         → 経過分を受け取り箱に記録して状態を消す
 * 状態:     { action:'timer_state' }
 * PC 用:    { action:'phone_sync' }         → 状態＋受け取り箱の中身をまとめて返す（Gドライブ同期を待たない）
 *
 * PC の計測をスマホから止める合図（pc_cmd。2026-12-01 見直し）：
 *  - 合図には番号（id）と頼んだ時刻（at）を付けて、スクリプト プロパティに置く（同じ合図が待っている間は、もう1つ作らない）
 *  - PC（phone_sync の proto が 2 以上）には、PC が「その番号を実行した」と返す（cmd_ack）まで同じ合図を渡し続ける。
 *    以前は渡す前に消していたので、PC が返事を受け取れない（時間切れ・通信の失敗）と合図が消え、計測が止まらなかった
 *  - PC は同じ番号を2回実行しない（PC 側で番号を覚える）。PC_CMD_TTL_MS を過ぎた合図は捨て、捨てたことを
 *    pc_cmd_last（state: expired）に残してスマホのページに出す（PC が長く止まっていた後に、新しい計測を止めないように）
 *  - 古い PC（proto なし）には、以前と同じく1回だけ渡して消す（何度も渡すと、次に始めた計測まで止めてしまうため）
 * PC の計測の様子（pc_timer）は CacheService に置く（表示だけに使う・何度も書くのでプロパティの回数を使わない）。
 * PC が最後に来た時刻（seen）もここに入れ、スマホのページは「PC と通信できているか」に使う */
const PC_CMD_TTL_MS = 3 * 60 * 1000;     // 停止の合図の期限（これより古い合図は PC に渡さず捨てる）
const PC_TIMER_FRESH_MS = 3 * 60 * 1000; // これより古い PC の計測の様子は「計測中」と見せない
const PC_REPORT_KEY = 'pc_report';       // CacheService の鍵（PC が phone_sync で送った計測の様子）
const PC_REPORT_KEEP_SEC = 21600;        // CacheService に置ける最長（6時間。公式の上限）
const PHONE_SYNC_PROTO = 2;              // phone_sync の取り決めの版（PC はこれを見て、合図の受け取りの返事・短い間隔を使う）

/** iPhone のタイマーを始める（2026-12-01 統合：同じ時間を二重に数えない）。
 *  すでに iPhone のタイマーが動いていれば断る（先の開始時刻を上書きして、計っていた分が消えないように。2つの端末・二重のタップ）。
 *  PC（小窓・集中モード）が計測中なら断る（PC の計測と同じ時間を二重に数えない。PC の様子は phone_sync が置いた pc_report。
 *  PC_TIMER_FRESH_MS より古い様子は「計測中」と見なさない）。どちらもスマホの合言葉でできることは増やさない */
function timerStart_(body) {
  const props = PropertiesService.getScriptProperties();
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const task = clip_(body.task || '勉強', TEXT_LIMITS.task);
    const now = nowMs_();
    const cur = parseJson_(props.getProperty('timer'));
    if (cur) {
      return { ok: false, error: 'iPhone のタイマーで「' + (cur.task || '') + '」を計測中です。先にストップしてください' };
    }
    const report = pcReport_(CacheService.getScriptCache());
    if (report && report.running && now - (Number(report.seen) || 0) < PC_TIMER_FRESH_MS) {
      return { ok: false, error: 'PC で「' + (report.task || '') + '」を計測中です。PC の計測を止めてから始めてください（同じ時間を二重に数えないため）' };
    }
    props.setProperty('timer', JSON.stringify({ task: task, started: now }));
    return { ok: true, task: task, started: now };
  } finally {
    lock.releaseLock();
  }
}

/** 今の時刻（ミリ秒）。テストで差し替えられるよう1か所にまとめる */
function nowMs_() {
  return Date.now();
}

/** JSON の文字を読む。読めなければ null */
function parseJson_(raw) {
  if (!raw) return null;
  try { return JSON.parse(raw); } catch (err) { return null; }
}

/** 待っている停止の合図（{id, cmd, at}）。期限を過ぎていれば消して pc_cmd_last に「期限切れ」と残し、null を返す。
 *  all はスクリプト プロパティをまとめて読んだもの（書いたら同じように直す） */
function pendingPcCmd_(props, all, now) {
  const raw = all.pc_cmd || '';
  if (!raw) return null;
  let cmd = parseJson_(raw);
  if (!cmd || typeof cmd !== 'object' || !cmd.id) {
    // 古い版が置いた合図（'pc_stop' の文字だけ）。頼んだ時刻が分からないので、いまを頼んだ時刻にして番号を付け直す
    cmd = { id: Utilities.getUuid(), cmd: 'pc_stop', at: now };
    all.pc_cmd = JSON.stringify(cmd);
    props.setProperty('pc_cmd', all.pc_cmd);
    return cmd;
  }
  if (now - Number(cmd.at || 0) >= PC_CMD_TTL_MS) {
    closePcCmd_(props, all, cmd, 'expired', now);
    return null;
  }
  return cmd;
}

/** 合図を片づける：消して、結果（done＝PC が実行した・expired＝期限切れ）を pc_cmd_last に残す。all も同じように直す。
 *  keepPending：結果の印だけを書き直し、待っている合図（pc_cmd）は消さない（期限切れの合図への返事が遅れて届いたとき、
 *  そのあとにスマホで押した新しい合図を消さないため） */
function closePcCmd_(props, all, cmd, state, now, keepPending) {
  all.pc_cmd_last = JSON.stringify({ id: cmd.id, state: state, at: Number(cmd.at) || 0, end: now });
  props.setProperty('pc_cmd_last', all.pc_cmd_last);
  if (!keepPending && all.pc_cmd !== undefined) {
    props.deleteProperty('pc_cmd');
    delete all.pc_cmd;
  }
}

/** スマホのページに見せる合図の様子：待っている（pending）／PC が実行した（done）／期限切れ（expired）。無ければ null */
function pcCmdView_(pending, all) {
  if (pending) return { id: pending.id, state: 'pending', at: pending.at };
  const last = parseJson_(all.pc_cmd_last || '');
  return last && last.id ? { id: last.id, state: last.state, at: last.at, end: last.end || 0 } : null;
}

/** PC が送った計測の様子（CacheService）。無ければ null */
function pcReport_(cache) {
  const r = parseJson_(cache.get(PC_REPORT_KEY));
  return r && typeof r === 'object' ? r : null;
}

/** all・cache を渡せば読み直さない（phone_sync の中から呼ぶとき） */
function timerState_(all, cache) {
  const props = PropertiesService.getScriptProperties();
  all = all || props.getProperties() || {};
  cache = cache || CacheService.getScriptCache();
  const now = nowMs_();
  const pending = pendingPcCmd_(props, all, now);
  const report = pcReport_(cache);
  // 計測中かどうかに関係なく返す：PC と最後に通信した時刻・小窓が項目選び待ちか・答え待ちの自動の計測・止めた結果
  const extra = {
    now: now,
    pc_seen: report ? Number(report.seen) || 0 : 0,
    pc: report ? Object.assign({ awaiting: !!report.awaiting, auto_pending: Number(report.auto_pending) || 0,
                                 last_stop: report.last_stop || null },
                               report.stopped_by ? { stopped_by: report.stopped_by } : {}) : null,
    cmd: pcCmdView_(pending, all),
  };
  const t = parseJson_(all.timer || '');
  if (t) {
    return Object.assign({ ok: true, running: true, source: 'phone', task: t.task, started: t.started,
                           elapsed_sec: Math.floor((now - t.started) / 1000) }, extra);
  }
  // スマホのタイマーが無ければ、PC（小窓/集中モード）の計測状態を返す（3分以上古ければ「計測中」と見せない）
  if (report && report.running && now - (Number(report.seen) || 0) < PC_TIMER_FRESH_MS) {
    return Object.assign({ ok: true, running: true, source: 'pc', task: report.task, started: report.started,
                           elapsed_sec: Math.floor((now - report.started) / 1000),
                           stop_requested: !!pending }, extra);
  }
  return Object.assign({ ok: true, running: false }, extra);
}

/** スマホから「PC の計測を止めて記録」。PC が phone_sync で受け取って実行し、実行したと返したら消す。
 *  すでに待っている合図があれば、それを返す（2回押しても合図は1つ） */
function pcStop_() {
  const props = PropertiesService.getScriptProperties();
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const all = props.getProperties() || {};
    const now = nowMs_();
    const pending = pendingPcCmd_(props, all, now);
    if (pending) return { ok: true, queued: true, id: pending.id, already: true, ttl_sec: PC_CMD_TTL_MS / 1000 };
    const cmd = { id: Utilities.getUuid(), cmd: 'pc_stop', at: now };
    props.setProperty('pc_cmd', JSON.stringify(cmd));
    return { ok: true, queued: true, id: cmd.id, ttl_sec: PC_CMD_TTL_MS / 1000 };
  } finally {
    lock.releaseLock();
  }
}

function timerStop_(body) {
  const props = PropertiesService.getScriptProperties();
  const raw = props.getProperty('timer');
  props.deleteProperty('timer');
  if (!raw) return { ok: false, error: 'timer not running' };
  let t;
  try { t = JSON.parse(raw); } catch (err) { return { ok: false, error: 'broken timer state' }; }
  const minutes = Math.max(0, Math.round((nowMs_() - t.started) / 60000));
  if (body && body.discard) return { ok: true, task: t.task, minutes: minutes, recorded: false };
  _appendInbox_({
    task: t.task, minutes: minutes,
    date: Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy-MM-dd'),
  });
  return { ok: true, task: t.task, minutes: minutes, recorded: true };
}

/** PC の計測の様子のうち、スマホのページに見せるものだけを取り出す（長さも切る） */
function cleanPcReport_(pc, now) {
  const out = { running: !!pc.running, seen: now };
  if (pc.running) {
    out.task = clip_(pc.task || '', TEXT_LIMITS.title);
    out.started = Number(pc.started) || now;
    out.source = clip_(pc.source || 'pc', TEXT_LIMITS.short);
  }
  out.awaiting = !!pc.awaiting;
  out.auto_pending = Math.max(0, Math.floor(Number(pc.auto_pending) || 0));
  const ls = pc.last_stop;
  if (ls && typeof ls === 'object') {
    out.last_stop = {
      cmd_id: clip_(ls.cmd_id || '', 64), state: clip_(ls.state || '', TEXT_LIMITS.short),
      task: clip_(ls.task || '', TEXT_LIMITS.title),
      minutes: Math.max(0, Math.floor(Number(ls.minutes) || 0)),
      credited: Math.max(0, Math.floor(Number(ls.credited) || 0)),
    };
    // 数えなかった内訳（本体の services/counting）・すでに止めていた理由と時刻（state: already）
    if (ls.detail) out.last_stop.detail = clip_(ls.detail, TEXT_LIMITS.title);
    if (ls.reason) out.last_stop.reason = clip_(ls.reason, TEXT_LIMITS.detail);
    if (ls.at_hm) out.last_stop.at_hm = clip_(ls.at_hm, TEXT_LIMITS.short);
  }
  // 本体が手のタイマーを止めた（席を離れた等）知らせ：理由・時刻・項目・計測した分・数えた分
  const sb = pc.stopped_by;
  if (sb && typeof sb === 'object') {
    const c = (sb.counted && typeof sb.counted === 'object') ? sb.counted : {};
    out.stopped_by = {
      reason: clip_(sb.reason || '', TEXT_LIMITS.detail), at_hm: clip_(sb.at_hm || '', TEXT_LIMITS.short),
      task: clip_(sb.task || '', TEXT_LIMITS.title),
      minutes: Math.max(0, Math.floor(Number(c.measured_min) || 0)),
      credited: Math.max(0, Math.floor(Number(c.credited_min) || 0)),
    };
  }
  return out;
}

function phoneSync_(body) {
  body = body || {};
  const props = PropertiesService.getScriptProperties();
  const cache = CacheService.getScriptCache();
  const all = props.getProperties() || {};
  const now = nowMs_();
  // PC 側の計測状態を預かる（スマホ用ページの表示用。CacheService に置く）
  if (body.pc_timer && typeof body.pc_timer === 'object') {
    cache.put(PC_REPORT_KEY, JSON.stringify(cleanPcReport_(body.pc_timer, now)), PC_REPORT_KEEP_SEC);
    if (all.pc_timer) props.deleteProperty('pc_timer');   // 古い版がプロパティに置いた分（もう読まない）
  }
  // スマホ用ページの選択肢・予定・課題（新しい PC は中身が変わったとき・5分ごとだけ送る）
  if (body.choices) {
    try {
      props.setProperty('choices', JSON.stringify(body.choices));
    } catch (err) { /* 大きすぎる等で保存できなければ、前の内容のまま */ }
  }
  // スマホからの停止の合図
  const proto = Number(body.proto) || 0;
  let pending = pendingPcCmd_(props, all, now);
  const ack = typeof body.cmd_ack === 'string' ? body.cmd_ack : '';
  if (ack) {
    const last = parseJson_(all.pc_cmd_last || '');
    if (pending && pending.id === ack) {
      closePcCmd_(props, all, pending, 'done', now);
      pending = null;
    } else if (last && last.id === ack && last.state === 'expired') {
      // 期限の直前に渡した合図を PC が実行していた（期限切れの印を直す。待っている新しい合図は消さない）
      closePcCmd_(props, all, last, 'done', now, true);
    }
  }
  let cmd = '', cmdId = '', cmdAt = 0;
  if (pending) {
    cmd = pending.cmd || 'pc_stop';
    cmdId = pending.id;
    cmdAt = Number(pending.at) || 0;
    if (proto < PHONE_SYNC_PROTO) {
      // 古い PC：受け取りの返事をしないので、以前と同じく1回だけ渡して消す
      closePcCmd_(props, all, pending, 'done', now);
      pending = null;
    }
  }
  // 受け取り箱：PC がもう取り込んだところ（inbox_after）より新しい記録が無ければ、ドライブを読まない
  let arr = [];
  const inboxTs = Number(all.inbox_ts || 0);
  const after = Number(body.inbox_after);
  const skip = all.inbox_ts !== undefined && all.inbox_ts !== null && isFinite(after) && body.inbox_after !== undefined
    && body.inbox_after !== null && inboxTs <= after;
  if (!skip) {
    const file = _inboxFile_();
    try { arr = JSON.parse(file.getBlob().getDataAsString() || '[]'); } catch (err) { arr = []; }
  }
  return { ok: true, proto: PHONE_SYNC_PROTO, version: SCRIPT_VERSION, timer: timerState_(all, cache), inbox: arr,
           inbox_skipped: skip, cmd: cmd, cmd_id: cmdId, cmd_at: cmdAt };
}

/** アプリの「カレンダー」「今日」に表示するために、メインカレンダー（既定のカレンダー）の
 *  予定を読み取り専用で返す。FocusCafe カレンダーは別カレンダーなので含まれない。
 *  { action:'list_events', range_start:'yyyy-MM-dd', range_end:'yyyy-MM-dd' } */
function listEvents_(body) {
  const cal = CalendarApp.getDefaultCalendar();
  const start = new Date(body.range_start + 'T00:00:00+09:00');
  const end = new Date(body.range_end + 'T23:59:59+09:00');
  const tz = 'Asia/Tokyo';
  const events = [];
  cal.getEvents(start, end).forEach(function (ev) {
    if ((ev.getDescription() || '').indexOf('fcid:') >= 0) return; // アプリが作ったものは除く
    const allday = ev.isAllDayEvent();
    const s = ev.getStartTime();
    const e = ev.getEndTime();
    let endDate = Utilities.formatDate(e, tz, 'yyyy-MM-dd');
    if (allday) {
      // 終日の終了は翌日0時（排他的）で返ってくるので、1ミリ秒戻して最終日にする
      endDate = Utilities.formatDate(new Date(e.getTime() - 1), tz, 'yyyy-MM-dd');
    }
    events.push({
      id: ev.getId(),
      title: ev.getTitle(),
      allday: allday,
      date: Utilities.formatDate(s, tz, 'yyyy-MM-dd'),
      endDate: endDate,
      start: allday ? '' : Utilities.formatDate(s, tz, 'HH:mm'),
      end: allday ? '' : Utilities.formatDate(e, tz, 'HH:mm'),
      location: ev.getLocation() || '',
      // 作成日時：面接などの予定で制限を外す特例は「開始の24時間以上前に作成」が条件（PC側で判定）
      created: Utilities.formatDate(ev.getDateCreated(), tz, "yyyy-MM-dd'T'HH:mm:ss"),
      // 繰り返しの予定か・自分が作った予定か（招待でないか）。どちらも特例の判定に使う（PC側）
      recurring: ev.isRecurringEvent(),
      ownedByMe: ev.isOwnedByMe(),
      // シートの写しが作った予定の印（行の ID。T…・E…）。写しが作った予定でなければ ''（照合でつないだ既存の予定・
      // 取り込んだ予定も ''。それらはシートのカレンダーID で見分ける）。第2段階でアプリが二重の表示を除くのに使う（2026-11-30 追加）
      sheetId: sheetTagOf_(ev),
    });
  });
  return { ok: true, calendar: cal.getName(), events: events };
}

/** 写しが作った予定の印（sheet_calendar.gs の SHEET_TAG_KEY＝行の ID、SHEET_TAG_SRC_KEY＝sync）の行の ID。
 *  写しが作った予定でなければ・読めなければ '' */
function sheetTagOf_(ev) {
  try {
    if (ev.getTag(SHEET_TAG_SRC_KEY) !== SHEET_TAG_SRC) return '';   // 写しが作った予定だけ
    return idKey_(ev.getTag(SHEET_TAG_KEY) || '');
  } catch (err) {
    return '';
  }
}

/** スマホ用ページの選択肢（必須・習慣・ルーレット項目・予定・課題）。PC が phone_sync で送ったもの（中身が変わったとき・5分ごと） */
function readChoices_() {
  const raw = PropertiesService.getScriptProperties().getProperty('choices');
  if (!raw) return { ok: false, error: 'PC からまだ届いていません（PC 側の起動後1分ほどで届きます）' };
  let pc;
  try { pc = JSON.parse(raw); } catch (err) { return { ok: false, error: 'broken choices' }; }
  pc.ok = true;
  pc.source = 'pc';
  pc.names = [].concat(pc.must || [], (pc.habits || []).map(function (h) { return h.title; }), pc.roulette || []);
  return pc;
}

function out_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function getCal_() {
  const cals = CalendarApp.getCalendarsByName(CAL_NAME);
  if (cals.length) return cals[0];
  return CalendarApp.createCalendar(CAL_NAME);
}

/** このアプリが作った予定の印（説明欄の最後の行 fcid:キー）からキーを読む。印が無ければ '' */
function _fcidKey_(ev) {
  const desc = ev.getDescription() || '';
  const i = desc.lastIndexOf('fcid:');
  return i >= 0 ? desc.substring(i + 5).trim() : '';
}

function _createEvent_(cal, ev) {
  const desc = (ev.desc || '') + '\nfcid:' + ev.key;
  if (ev.allday) {
    if (ev.end && ev.end !== ev.start) {
      // 期間もの（例：5日間のインターン）。終了日は翌日0時（排他的）で渡す
      const endEx = new Date(ev.end + 'T00:00:00+09:00');
      endEx.setDate(endEx.getDate() + 1);
      return cal.createAllDayEvent(ev.title, new Date(ev.start + 'T00:00:00+09:00'), endEx, { description: desc });
    }
    return cal.createAllDayEvent(ev.title, new Date(ev.start + 'T00:00:00+09:00'), { description: desc });
  }
  return cal.createEvent(ev.title, new Date(ev.start + '+09:00'), new Date(ev.end + '+09:00'), { description: desc });
}

/** 範囲内の「このアプリが作った予定」を送られた内容に入れ替える（2026-11-08 見直し）：
 *  1. ロックを取る（2つの同期が同時に動いて二重に作らない）
 *  2. 新しい予定を先に全部作る
 *  3. 古い予定を消す。ただし、新しく作れなかったキーの古い予定は残す（途中で失敗してもカレンダーを空にしない）
 *  戻り値：created（作れた件数）・failed（作れなかった件数）・deleted（消した古い予定の件数） */
function syncEvents_(body) {
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);  // 30秒待っても取れなければ例外（PC 側は失敗として記録し、次の回にやり直す）
  try {
    const cal = getCal_();
    const start = new Date(body.range_start + 'T00:00:00+09:00');
    const end = new Date(body.range_end + 'T23:59:59+09:00');
    const old = cal.getEvents(start, end).filter(function (ev) { return _fcidKey_(ev) !== ''; });
    const failedKeys = {};
    let created = 0, failed = 0;
    (body.events || []).forEach(function (ev) {
      try {
        _createEvent_(cal, ev);
        created++;
      } catch (err) {
        failed++;
        failedKeys[String(ev.key)] = true;   // 1件の失敗で全体を止めない。この予定の古い分は消さない
      }
    });
    let deleted = 0;
    old.forEach(function (ev) {
      if (failedKeys[_fcidKey_(ev)]) return;
      try { ev.deleteEvent(); deleted++; } catch (err) { /* 消せなかった古い分は次の同期で消す */ }
    });
    return { ok: true, created: created, failed: failed, deleted: deleted };
  } finally {
    lock.releaseLock();
  }
}

function _inboxFile_() {
  const it = DriveApp.getFoldersByName(FOLDER_NAME);
  const folder = it.hasNext() ? it.next() : DriveApp.createFolder(FOLDER_NAME);
  const files = folder.getFilesByName(FILE_NAME);
  return files.hasNext() ? files.next() : folder.createFile(FILE_NAME, '[]');
}

/** iPhoneショートカットからの「支出」「単発予定」「課題メモ」「習慣の完了」を受け取り箱に追記する。
 *  習慣完了: { action:'add', type:'habit_done', title(習慣名) }（PC には参考の記録として残るだけ。習慣は完了にならない）
 *  支出:     { action:'add', type:'money', amount, category, detail }
 *  予定:     { action:'add', type:'event', title, date(yyyy-MM-dd), start(HH:mm), end(HH:mm) }
 *            複数日にまたがる予定は endDate(yyyy-MM-dd) も送る（date〜endDate の毎日に登録される）
 *  課題メモ: { action:'add', type:'asg_note', title(課題名の一部でOK), note, progress(0-100・空OK) }
 *            一致する課題があればメモ追記＋進捗更新、無ければ新しい課題として作成される
 *  デスクトップ側のアプリが5分おきに読み取って、手入力と同じ形で登録する。 */
function appendItem_(body) {
  const count = _appendInbox_({
    // 長すぎる文字は切る（TEXT_LIMITS）。日付・時刻・進捗・種類は短い決まった形なので short で切る
    type: clip_(body.type || '', TEXT_LIMITS.short),
    amount: body.amount,
    category: clip_(body.category || '', TEXT_LIMITS.category),
    detail: clip_(body.detail || '', TEXT_LIMITS.detail),
    title: clip_(body.title || '', TEXT_LIMITS.title),
    date: clip_(body.date || '', TEXT_LIMITS.short),
    endDate: clip_(body.endDate || '', TEXT_LIMITS.short),
    start: clip_(body.start || '', TEXT_LIMITS.short),
    end: clip_(body.end || '', TEXT_LIMITS.short),
    note: clip_(body.note || '', TEXT_LIMITS.note),
    progress: clip_(body.progress || '', TEXT_LIMITS.short),
  });
  return { ok: true, count: count };
}

const INBOX_KEEP_DAYS = 30;  // 受け取り箱に残す日数（PC は ts で取り込み済みを見分けるので、古い分は消してよい）

/** 受け取り箱に1件足す。スマホから続けて送られても片方が上書きで消えないよう、
 *  スクリプトのロック（LockService 公式）で1件ずつ書く。ついでに古い記録を消して箱が増え続けないようにする。
 *  ts（記録の印）はロックの中で付け、箱の中の最後の ts より必ず大きくする
 *  （PC は「取り込んだ最後の ts」より後だけを読むので、ロック待ちの間に後から入った記録を読み落とさないように）。
 *  戻り値は追記後の件数 */
function _appendInbox_(item) {
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);  // 10秒待っても取れなければ例外（記録は失敗として返る）
  try {
    const file = _inboxFile_();
    let arr = [];
    try { arr = JSON.parse(file.getBlob().getDataAsString() || '[]'); } catch (err) { arr = []; }
    const now = Date.now() / 1000;
    const cutoff = now - INBOX_KEEP_DAYS * 24 * 3600;
    let lastTs = 0;
    arr.forEach(function (x) { lastTs = Math.max(lastTs, Number(x && x.ts) || 0); });
    arr = arr.filter(function (x) { return Number(x && x.ts) >= cutoff; });
    item.ts = Math.max(now, lastTs + 0.001);
    arr.push(item);
    // 最後に足した記録の印。phone_sync は、PC がこれより後をもう取り込んでいればドライブを読まない（2026-12-01）。
    // ファイルより先に書く（ファイルの書き込みに失敗しても、印が大きいほうにずれるだけで、読み落としにはならない）
    PropertiesService.getScriptProperties().setProperty('inbox_ts', String(item.ts));
    file.setContent(JSON.stringify(arr));
    return arr.length;
  } finally {
    lock.releaseLock();
  }
}

