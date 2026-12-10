/**
 * スプレッドシート連携（第1段階）：計算だけの関数（2026-11-30）
 *
 * ここには Google の部品（SpreadsheetApp・CalendarApp・Utilities など）に触る書き方を入れない。
 * 日付・時刻はすべて文字（'yyyy-MM-dd'・'HH:mm'）で受け取り、文字で返す（「今日」は呼び出し側が Asia/Tokyo で作って渡す）。
 * gas/tests/sheet_logic.test.js が Node でこのファイルを読み込んで確かめる（backend/tests/test_gas_source.py も見る）。
 * 外から呼ばれないように、関数の名前はすべて「_」で終える。
 * 1つのファイルの最上位で、ほかのファイルの関数・定数を使わない（Apps Script はファイルを順に読むため）。
 */

/** シートのタブの名前 */
const SHEET_TABS = {
  TASKS: 'やること',
  DONE: '完了・やめたもの',
  MEMO: '思考メモ',
  EVENTS: '予定',
  IMPORT: '取込候補',
  MATCH: '照合候補',
};

/** 各タブで使う見出し（1行目）。列は見出しの名前で引くので、並びが変わっても壊れない。
 *  ここに無い見出しの列はそのまま残す（読まない・書かない） */
const SHEET_HEADERS = {
  TASKS: ['状態', '区分', 'やること', '締切・日時', '次にやる一歩', '目安(分)', '実際(分)', '外れ度', '振り返り',
    'メモ', '出どころ', '締切日', '締切時刻', 'やる日', 'ID', 'やった時間(分)', 'カレンダーID'],
  DONE: ['終わった日', '区分', 'やること', '結果', '目安(分)', '実際(分)', '外れ度', '振り返り', 'ID', '締切日'],
  MEMO: ['ID', '書いた日時', 'メモ', '状態', '振り分けた日時', '行き先ID'],
  EVENTS: ['ID', '日付', '開始', '終了', '区分', '予定', '場所', 'メモ', '状態', 'カレンダーID'],
  IMPORT: ['了承', '日付', '開始', '終了', '区分', '予定', '場所', 'メモ', '繰り返し', '自分で作成', 'カレンダーID', '取込済みID'],
  MATCH: ['了承', '点数', 'ID', 'やること', '締切日', '締切時刻', '予定の題名', '予定の日付', '予定の時刻', 'カレンダーID', '確定済み'],
};

/** 数式が入っている列（数式が見つからなくても、この名前の列には書き込まない） */
const SHEET_FORMULA_HEADERS = ['外れ度'];

/** 列の種類（見出しの名前で決める）。日付は値（Date）で読み、Date で書く。時刻は表示の文字で読み、'HH:mm' で書く。
 *  ここに無い見出しは「文字」：書くときはセルを文字の書式（@）にしてから書く（「1/2」が日付に、「TRUE」が真偽に変わらないように） */
const SHEET_DATE_HEADERS = ['締切日', 'やる日', '日付', '終わった日'];
const SHEET_TIME_HEADERS = ['締切時刻', '開始', '終了'];
const SHEET_NUMBER_HEADERS = ['目安(分)', '実際(分)', 'やった時間(分)'];
const SHEET_BOOL_HEADERS = ['了承'];

/** ID の頭の文字（その種類の最大の番号＋1 で新しい ID を作る） */
const SHEET_ID_PREFIX = { TASK: 'T', EVENT: 'E', MEMO: 'M' };

/** 状態の値 */
const TASK_DONE_STATUS = '完了';
const MEMO_STATUS = { NEW: '未振り分け', TASK: 'やることへ', EVENT: '予定へ', KEEP: '残す', DROP: '捨てる' };

/** 「今日やること」の決め方の値 */
const SHEET_DAILY_CAP_DEFAULT = 90;   // 1日あたりの必要時間の上限（分）の初期値
const SHEET_DAILY_CAP_MIN = 10;
const SHEET_DAILY_CAP_MAX = 600;
const SHEET_WEEK_DAYS = 7;            // 2段目（今週締切）：締切日が今日から7日以内

/** 締切の予定の通知：前日のこの時刻に出す（締切の予定はすべて終日。2026-11-30 統括の決定） */
const DEADLINE_REMIND_HM = '20:00';
/** カレンダーの通知の分数の範囲（CalendarEvent.addPopupReminder の公式の範囲：5分〜4週間） */
const REMIND_MIN_MINUTES = 5;
const REMIND_MAX_MINUTES = 40320;

/** 予定の初回取り込みの終わりの日（この日を含む） */
const SHEET_IMPORT_END = '2027-03-31';
/** 取り込みから外す題名（「締切」を含む・この文字で始まる） */
const IMPORT_SKIP_CONTAINS = ['締切'];
const IMPORT_SKIP_PREFIXES = ['【完了', '【提出完了', '【見送り'];

/** 照合の候補に出す最低の点数（0〜100） */
const MATCH_MIN_SCORE = 30;
/** 1つのやることに出す候補の数 */
const MATCH_MAX_CANDIDATES = 2;

const WEEKDAY_JA = ['日', '月', '火', '水', '木', '金', '土'];

/* ===== 文字・数 ===== */

/** 見出しを比べるための形（全角・半角の違い、空白の違いを無くす。例：「目安（分）」→「目安(分)」） */
function headerKey_(s) {
  return String(s === undefined || s === null ? '' : s).normalize('NFKC').replace(/\s+/g, '');
}

/** セルの中身を前後の空白を除いた文字にする */
function cellText_(v) {
  return String(v === undefined || v === null ? '' : v).trim();
}

/** 分数として読む（「90」「90分」「1,200」）。読めなければ null */
function parseMinutes_(v) {
  const s = cellText_(v).normalize('NFKC').replace(/,/g, '').replace(/分$/, '');
  if (s === '' || !/^-?\d+(\.\d+)?$/.test(s)) return null;
  return Number(s);
}

/** 列の種類：'date'・'time'・'number'・'bool'・'text' */
function colKind_(name) {
  const k = headerKey_(name);
  const has = function (list) { return list.map(headerKey_).indexOf(k) >= 0; };
  if (has(SHEET_DATE_HEADERS)) return 'date';
  if (has(SHEET_TIME_HEADERS)) return 'time';
  if (has(SHEET_NUMBER_HEADERS)) return 'number';
  if (has(SHEET_BOOL_HEADERS)) return 'bool';
  return 'text';
}

/** 文字の UTF-8 のバイト数（スクリプト プロパティの1つの値の上限 9KB に収まるかを確かめる） */
function utf8Bytes_(s) {
  let n = 0;
  const t = String(s);
  for (let i = 0; i < t.length; i++) {
    const c = t.charCodeAt(i);
    if (c < 0x80) n += 1;
    else if (c < 0x800) n += 2;
    else if (c >= 0xd800 && c <= 0xdbff) { n += 4; i++; }   // サロゲートペア（4バイトの文字）
    else n += 3;
  }
  return n;
}

/* ===== 日付・時刻（文字で扱う。タイムゾーンに左右されない） ===== */

/** 日付の文字を 'yyyy-MM-dd' にそろえる（「2026-12-05」「2026/12/5」「2026/12/05 0:00:00」「2026年12月5日」）。読めなければ '' */
function normDate_(v) {
  const s = cellText_(v).normalize('NFKC');
  const m = /^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T(].*)?$/.exec(s) || /^(\d{4})年(\d{1,2})月(\d{1,2})日.*$/.exec(s);
  if (!m) return '';
  return ymdOf_(Number(m[1]), Number(m[2]), Number(m[3]));
}

/** 年の無い日付（「12/5」「12月5日」「12/5(土)」）も読む。年は今日に近いほう（今年の日付が今日より半年以上前なら来年） */
function normDateLoose_(v, today) {
  const full = normDate_(v);
  if (full) return full;
  const s = cellText_(v).normalize('NFKC');
  const m = /^(\d{1,2})[/.](\d{1,2})(?:[ (].*)?$/.exec(s) || /^(\d{1,2})月(\d{1,2})日.*$/.exec(s);
  if (!m || !today) return '';
  const y = Number(today.slice(0, 4));
  const thisYear = ymdOf_(y, Number(m[1]), Number(m[2]));
  if (!thisYear) return '';
  return diffDays_(today, thisYear) < -183 ? ymdOf_(y + 1, Number(m[1]), Number(m[2])) : thisYear;
}

/** 年・月・日 → 'yyyy-MM-dd'（ありえない日付は ''） */
function ymdOf_(y, mo, d) {
  if (mo < 1 || mo > 12 || d < 1 || d > 31) return '';
  const t = new Date(Date.UTC(y, mo - 1, d));
  if (t.getUTCFullYear() !== y || t.getUTCMonth() !== mo - 1 || t.getUTCDate() !== d) return '';   // 2月30日など
  return y + '-' + pad2_(mo) + '-' + pad2_(d);
}

/** 時刻の文字を 'HH:mm' にそろえる（「9:00」「09:00:00」「23:59」「午後11:59」「11:59 PM」）。読めなければ '' */
function normTime_(v) {
  const s = cellText_(v).normalize('NFKC');
  const m = /^(午前|午後)?\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp][Mm])?$/.exec(s);
  if (!m) return '';
  let h = Number(m[2]);
  const mi = Number(m[3]);
  const pm = m[1] === '午後' || /^pm$/i.test(m[4] || '');
  const am = m[1] === '午前' || /^am$/i.test(m[4] || '');
  if ((pm || am) && (h < 1 || h > 12)) return '';
  if (pm && h < 12) h += 12;
  if (am && h === 12) h = 0;
  if (h > 23 || mi > 59) return '';
  return pad2_(h) + ':' + pad2_(mi);
}

function pad2_(n) {
  return (n < 10 ? '0' : '') + n;
}

/** 'yyyy-MM-dd' を暦の日数（1970-01-01 からの日数）にする */
function dayNumber_(ymd) {
  const p = ymd.split('-');
  return Math.round(Date.UTC(Number(p[0]), Number(p[1]) - 1, Number(p[2])) / 86400000);
}

/** b − a の日数（どちらも 'yyyy-MM-dd'） */
function diffDays_(a, b) {
  return dayNumber_(b) - dayNumber_(a);
}

/** 'yyyy-MM-dd' に n 日足す */
function addDays_(ymd, n) {
  const t = new Date((dayNumber_(ymd) + n) * 86400000);
  return t.getUTCFullYear() + '-' + pad2_(t.getUTCMonth() + 1) + '-' + pad2_(t.getUTCDate());
}

/** 'HH:mm' を 0時からの分にする */
function hmMinutes_(hm) {
  const p = hm.split(':');
  return Number(p[0]) * 60 + Number(p[1]);
}

/** 人が読む締切の文字（「締切・日時」の列に入れる）。例：'12/5(金) 23:59'・'12/5(金)' */
function deadlineLabel_(due, time) {
  if (!due) return '';
  const p = due.split('-');
  const w = WEEKDAY_JA[new Date(dayNumber_(due) * 86400000).getUTCDay()];
  return Number(p[1]) + '/' + Number(p[2]) + '(' + w + ')' + (time ? ' ' + time : '');
}

/** 'yyyy-MM-dd' → 'm/d' */
function shortDate_(ymd) {
  const p = ymd.split('-');
  return Number(p[1]) + '/' + Number(p[2]);
}

/* ===== ID ===== */

/** ID を比べる形（全角・半角、大文字・小文字、前後の空白をそろえる）。ID はどこでもこの形で比べる */
function idKey_(id) {
  return cellText_(id).normalize('NFKC').toUpperCase();
}

/** ID の番号（'T012' → 12）。形が違えば null */
function idNumber_(id, prefix) {
  const m = new RegExp('^' + prefix + '(\\d+)$').exec(idKey_(id));
  return m ? Number(m[1]) : null;
}

/** その種類の最大の番号＋1 の ID（番号は3桁以上。例：T039 の次は T040、T999 の次は T1000） */
function nextId_(prefix, ids) {
  let max = 0;
  (ids || []).forEach(function (id) {
    const n = idNumber_(id, prefix);
    if (n !== null && n > max) max = n;
  });
  const n = String(max + 1);
  return prefix + (n.length < 3 ? ('000' + n).slice(-3) : n);
}

/* ===== 見出し ===== */

/** 1行目の見出し → { 見出しの形: 列の番号（0から） }。同じ見出しが2つあれば最初の列 */
function headerMap_(headerRow) {
  const map = {};
  (headerRow || []).forEach(function (h, i) {
    const k = headerKey_(h);
    if (k !== '' && !(k in map)) map[k] = i;
  });
  return map;
}

/** 必要な見出しのうち、無いもの */
function missingHeaders_(map, names) {
  return names.filter(function (n) { return !(headerKey_(n) in map); });
}

/** 列の番号（無ければ -1） */
function colOf_(map, name) {
  const k = headerKey_(name);
  return k in map ? map[k] : -1;
}

/** 書いてよい列か（数式の列・数式の見出しの列には書かない） */
function writableCol_(name, formulaCols, map) {
  const col = colOf_(map, name);
  if (col < 0) return false;
  if (formulaCols.indexOf(col) >= 0) return false;
  return SHEET_FORMULA_HEADERS.map(headerKey_).indexOf(headerKey_(name)) < 0;
}

/** 書く列の番号を、続いている並びごとにまとめる（数式の列をまたがないように書くため）。
 *  例：[0,1,2,4,5] → [[0,1,2],[4,5]] */
function colRuns_(cols) {
  const sorted = cols.slice().sort(function (a, b) { return a - b; });
  const runs = [];
  sorted.forEach(function (c) {
    const last = runs.length ? runs[runs.length - 1] : null;
    if (last && c === last[last.length - 1] + 1) last.push(c);
    else if (!last || c !== last[last.length - 1]) runs.push([c]);
  });
  return runs;
}

/* ===== 今日やること（3段）と今日の分 ===== */

/** やることの1行（見出しの名前 → 表示の文字）を計算に使う形にする */
function taskFromRow_(row) {
  return {
    id: cellText_(row['ID']),
    name: cellText_(row['やること']),
    status: cellText_(row['状態']),
    category: cellText_(row['区分']),
    due: normDate_(row['締切日']),
    due_time: normTime_(row['締切時刻']),
    do_date: normDate_(row['やる日']),
    estimate: parseMinutes_(row['目安(分)']),
    done_min: parseMinutes_(row['やった時間(分)']) || 0,
    next_step: cellText_(row['次にやる一歩']),
  };
}

/** 1日あたりの必要時間（分）＝（目安 − やった時間）÷ 今日を含めた締切までの日数。
 *  目安か締切日が空・締切を過ぎている・今日が締切のときは null（計算しない） */
function perDayMinutes_(task, today) {
  if (task.estimate === null || !task.due) return null;
  const days = diffDays_(today, task.due) + 1;
  if (days < 2) return null;   // 今日が締切・期限切れは「終わった／終わっていない」の2択だけ
  return Math.max(0, task.estimate - (task.done_min || 0)) / days;
}

/** 何段目か。{tier: 1|2|3|0（完了）, reasons: [...], per_day, today_min}
 *  1段目：完了でなく、やる日が今日・締切日が今日・締切日を過ぎている・1日あたりの必要時間が上限を超えている、のどれか
 *  2段目：1段目以外で、締切日が今日から7日以内
 *  3段目：それ以外
 *  today_min（今日の分）：必要時間が上限を超えて1段目に入ったもの（締切が今日でも期限切れでもない）だけ。
 *  その日の必要時間（切り上げ） */
function tierOf_(task, today, cap) {
  if (task.status === TASK_DONE_STATUS) return { tier: 0, reasons: [], per_day: null, today_min: null };
  const reasons = [];
  if (task.do_date && task.do_date === today) reasons.push('やる日');
  if (task.due && task.due === today) reasons.push('締切が今日');
  if (task.due && task.due < today) reasons.push('期限切れ');
  const perDay = perDayMinutes_(task, today);
  const over = perDay !== null && perDay > cap;
  if (over) reasons.push('必要時間が上限超え');
  if (reasons.length) {
    const urgent = !!task.due && task.due <= today;
    return { tier: 1, reasons: reasons, per_day: perDay, today_min: (over && !urgent) ? Math.ceil(perDay) : null };
  }
  if (task.due && diffDays_(today, task.due) <= SHEET_WEEK_DAYS) {
    return { tier: 2, reasons: ['今週締切'], per_day: perDay, today_min: null };
  }
  return { tier: 3, reasons: [], per_day: perDay, today_min: null };
}

/** 段の中の並び：締切の早い順（締切なしは後）→ ID の順 */
function compareTasks_(a, b) {
  const ad = a.due || '9999-99-99', bd = b.due || '9999-99-99';
  if (ad !== bd) return ad < bd ? -1 : 1;
  const at = a.due_time || '99:99', bt = b.due_time || '99:99';
  if (at !== bt) return at < bt ? -1 : 1;
  return a.id < b.id ? -1 : (a.id > b.id ? 1 : 0);
}

/** 上限の分数を範囲の中にそろえる（読めなければ初期値） */
function normCap_(v) {
  const n = parseMinutes_(v);
  if (n === null || n < SHEET_DAILY_CAP_MIN || n > SHEET_DAILY_CAP_MAX) return SHEET_DAILY_CAP_DEFAULT;
  return Math.round(n);
}

/** ショートカットに出す文字（時刻つきの予定 → 今日やること → 今週締切） */
function todayText_(today, events, tier1, tier2) {
  const lines = [deadlineLabel_(today, '') + ' の予定'];
  if (!events.length) lines.push('（なし）');
  events.forEach(function (e) {
    const tm = e.start ? (e.start + (e.end && e.end !== e.start ? '〜' + e.end : '')) : '終日';
    lines.push(tm + ' ' + e.title);
  });
  lines.push('', '今日やること');
  if (!tier1.length) lines.push('（なし）');
  tier1.forEach(function (t) { lines.push('・' + taskLine_(t, true)); });
  lines.push('', '今週締切');
  if (!tier2.length) lines.push('（なし）');
  tier2.forEach(function (t) { lines.push('・' + taskLine_(t, false)); });
  return lines.join('\n');
}

function taskLine_(t, withToday) {
  let s = t.name;
  if (t.due) s += '（締切 ' + shortDate_(t.due) + (t.due_time ? ' ' + t.due_time : '') + '）';
  if (withToday && t.today_min) s += ' 今日の分 ' + t.today_min + '分';
  if (t.pending_done) s += ' ※スマホで完了済み';
  return s;
}

/* ===== カレンダーの題名 ===== */

/** 題名の頭の【…】を分ける。'【大学】情報実験' → {category:'大学', name:'情報実験'}。'【大学・締切】…' の区分は '大学' */
function splitTitlePrefix_(title) {
  const s = cellText_(title);
  const m = /^【([^】]*)】\s*(.*)$/.exec(s);
  if (!m) return { category: '', name: s };
  const cat = m[1].split('・')[0].trim();
  return { category: cat, name: m[2].trim() };
}

/** 予定の題名：【区分】予定（すでに【で始まっていればそのまま） */
function eventTitle_(category, title) {
  const t = cellText_(title);
  if (t.charAt(0) === '【' || !cellText_(category)) return t;
  return '【' + cellText_(category) + '】' + t;
}

/** 締切の予定の題名：【区分・締切】やること（締切時刻があれば最後に（hh:mm））。区分が無ければ【締切】。
 *  締切の予定は時刻があっても終日にするので、時刻は題名で伝える */
function deadlineTitle_(category, name, time) {
  const c = cellText_(category);
  return '【' + (c ? c + '・' : '') + '締切】' + cellText_(name) + (time ? '（' + time + '）' : '');
}

/** 完了したときの題名：頭に【完了 m/d】（すでに【完了 で始まっていればそのまま） */
function doneTitle_(title, ymd) {
  const t = cellText_(title);
  if (t.indexOf('【完了') === 0) return t;
  return '【完了 ' + shortDate_(ymd) + '】' + t;
}

/* ===== 通知 ===== */

/** 締切の前日の remindHm（省略時は DEADLINE_REMIND_HM）に通知を出すための「開始の何分前」。
 *  締切の予定は終日なので、開始はその日の 0:00（東京）。公式の範囲（5分〜40320分）に収める */
function remindMinutes_(remindHm) {
  const n = 24 * 60 - hmMinutes_(remindHm || DEADLINE_REMIND_HM);
  return Math.min(REMIND_MAX_MINUTES, Math.max(REMIND_MIN_MINUTES, n));
}

/* ===== 取り込み・照合 ===== */

/** 取り込みから外す理由（外さなければ ''） */
function importSkipReason_(title) {
  const t = cellText_(title);
  for (let i = 0; i < IMPORT_SKIP_CONTAINS.length; i++) {
    if (t.indexOf(IMPORT_SKIP_CONTAINS[i]) >= 0) return '題名に「' + IMPORT_SKIP_CONTAINS[i] + '」';
  }
  for (let i = 0; i < IMPORT_SKIP_PREFIXES.length; i++) {
    if (t.indexOf(IMPORT_SKIP_PREFIXES[i]) === 0) return '題名が「' + IMPORT_SKIP_PREFIXES[i] + '」で始まる';
  }
  return '';
}

/** 照合のために題名をそろえる（頭の【…】・「締切」・空白・記号を除き、全角半角と大文字小文字をそろえる） */
function matchKey_(title) {
  let s = cellText_(title).normalize('NFKC').toLowerCase();
  s = s.replace(/【[^】]*】/g, '').replace(/\[[^\]]*\]/g, '');
  s = s.replace(/締切|締め切り|しめきり|〆切|提出期限|期限/g, '');
  return s.replace(/[\s　、。・,.:：;；!！?？()（）「」『』\-_/〜~]/g, '');
}

/** 2つの題名の似ている度合い（0〜100）。片方がもう片方に含まれれば高く、それ以外は2文字ずつの重なり（Dice） */
function matchScore_(a, b) {
  const x = matchKey_(a), y = matchKey_(b);
  if (!x || !y) return 0;
  if (x === y) return 100;
  if (x.indexOf(y) >= 0 || y.indexOf(x) >= 0) {
    const shorter = Math.min(x.length, y.length), longer = Math.max(x.length, y.length);
    return Math.round(60 + 40 * shorter / longer);
  }
  const grams = function (s) {
    const out = {};
    if (s.length < 2) { out[s] = 1; return out; }
    for (let i = 0; i < s.length - 1; i++) { const g = s.substr(i, 2); out[g] = (out[g] || 0) + 1; }
    return out;
  };
  const gx = grams(x), gy = grams(y);
  let both = 0, nx = 0, ny = 0;
  Object.keys(gx).forEach(function (g) { nx += gx[g]; if (gy[g]) both += Math.min(gx[g], gy[g]); });
  Object.keys(gy).forEach(function (g) { ny += gy[g]; });
  return Math.round(100 * 2 * both / (nx + ny));
}

/** 「了承」の列に印があるか：チェックボックスの値が true のときだけ（文字は了承とみなさない＝付け忘れの側に倒す） */
function isApproved_(v) {
  return v === true;
}

/* ===== 受け取る値 ===== */

/** 二重実行を防ぐための依頼の番号（英数字・-・_ の64文字まで）。形が違えば '' */
function cleanReqId_(v) {
  const s = cellText_(v);
  return /^[A-Za-z0-9_-]{1,64}$/.test(s) ? s : '';
}

/** 受け取った文字を1行の短い値にする（改行を除き、上限で切る） */
function oneLine_(v, max) {
  return cellText_(v).replace(/[\r\n\t]+/g, ' ').slice(0, max);
}

/** シートに書く文字が数式として読まれないようにする（先頭が = + - @ なら ' を付ける） */
function safeCell_(v) {
  if (typeof v !== 'string') return v;
  return /^[=+\-@]/.test(v) ? "'" + v : v;
}
