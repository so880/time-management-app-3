// 日付・時刻・分数の書式（どの画面もここを使う）
// 日付はすべて「端末の現地時刻」で扱う（toISOString は UTC なので、日本では朝9時前に前日になる）

export const pad2 = (n) => String(n).padStart(2, '0')

// Date → "YYYY-MM-DD"（現地時刻）
export function ymd(d = new Date()) {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
}

// Date → "YYYY-MM"（現地時刻）
export const ym = (d = new Date()) => ymd(d).slice(0, 7)

// "YYYY-MM-DD" → その日の 0:00（現地時刻）の Date
export const parseYmd = (s) => new Date(String(s) + 'T00:00:00')

// n 日後（負なら前）の Date。日付で足す（夏時間などで 24 時間ずれない）
export function addDays(d, n) {
  const x = new Date(d)
  x.setDate(x.getDate() + n)
  return x
}

// "HH:MM"（後ろに秒などが付いていてもよい）→ 0時からの分。空・"〜"・"終日" などの時刻でない値は null
// （呼ぶ側で null の扱いを決める。0 にすると 0:00 と区別できない）
export function hmToMin(hm) {
  const x = /^(\d{1,2}):(\d{1,2})/.exec(String(hm ?? ''))
  return x ? Number(x[1]) * 60 + Number(x[2]) : null
}

// 分 → "HH:MM"
export const fmtHM = (min) => `${pad2(Math.floor(min / 60))}:${pad2(Math.round(min % 60))}`

// Date（または ms）→ "HH:MM"
export function hmOf(d = new Date()) {
  const x = new Date(d)
  return fmtHM(x.getHours() * 60 + x.getMinutes())
}

// 秒（0 以上の整数）→ 時計の形。違いは2つだけ：
// hours＝1時間以上を "H:MM:SS" にする（しないなら分は 60 を超えてもそのまま）、pad＝1時間未満の分をゼロ埋めする
function clockOf(s, { hours, pad }) {
  const h = hours ? Math.floor(s / 3600) : 0
  const m = Math.floor((hours ? s % 3600 : s) / 60)
  return h > 0 ? `${h}:${pad2(m)}:${pad2(s % 60)}` : `${pad ? pad2(m) : m}:${pad2(s % 60)}`
}

// 秒 → "MM:SS"／1時間以上は "H:MM:SS"（ホームの計測・残り時間）
export const fmtClock = (sec) => clockOf(Math.max(0, Math.floor(sec)), { hours: true, pad: true })
// 秒 → "MM:SS"（分は 60 を超えてもそのまま。集中モード・SOS のタイマー）
export const fmtMS = (sec) => clockOf(Math.max(0, Math.floor(sec)), { hours: false, pad: true })
// 秒 → "M:SS"／1時間以上は "H:MM:SS"（スマホのホームの経過時間。空は 0）
export const fmtClockShort = (sec) => clockOf(Math.max(0, Math.floor(sec || 0)), { hours: true, pad: false })
// 秒 → "M:SS"（分は 60 を超えてもそのまま。在席の調整・映り方の確認の残り時間。空・数でない値は 0）
export const fmtMSShort = (sec) => clockOf(Math.max(0, Math.floor(Number(sec) || 0)), { hours: false, pad: false })

// 曜日の名前（月曜始まり。0=月 … 6=日。本体の weekday と同じ並び）
export const DAY_NAMES = ['月', '火', '水', '木', '金', '土', '日']

// Date → 曜日の番号（月=0 … 日=6。本体の weekday() と同じ並び。Date.getDay() は日=0 なのでずらす）
export const weekdayIdx = (d = new Date()) => (d.getDay() + 6) % 7

// Date → 曜日の名前（"月" など）
export const weekdayJa = (d = new Date()) => DAY_NAMES[weekdayIdx(d)]

// 'YYYY-MM-DD' 同士の差（日数・絶対値。カードの明細・Amazon の突き合わせ用）
export function dayDiff(a, b) {
  return Math.abs(parseYmd(a) - parseYmd(b)) / 86400000
}

// a から b まで何日か（符号つき。b が後なら正）。'YYYY-MM-DD' か Date
export function daysBetween(a, b) {
  const da = typeof a === 'string' ? parseYmd(a) : new Date(a.getFullYear(), a.getMonth(), a.getDate())
  const db = typeof b === 'string' ? parseYmd(b) : new Date(b.getFullYear(), b.getMonth(), b.getDate())
  return Math.round((db - da) / 86400000)
}

// 今日から n 日（daysBetween の結果）→「今日」「明日」「昨日」「3日後」「2日前」
export function relDayLabel(n) {
  if (n === 0) return '今日'
  if (n === 1) return '明日'
  if (n === -1) return '昨日'
  return n > 0 ? `${n}日後` : `${-n}日前`
}

// 'YYYY-MM-DD' → "11/8"（pad=true なら "11/08"）
export function fmtMD(s, pad = false) {
  const m = String(s).slice(5, 7)
  const d = String(s).slice(8, 10)
  return pad ? `${m}/${d}` : `${parseInt(m, 10)}/${parseInt(d, 10)}`
}

// 'YYYY-MM-DD' → "11月8日"
export const fmtMDJa = (s) => `${parseInt(String(s).slice(5, 7), 10)}月${parseInt(String(s).slice(8, 10), 10)}日`

// 分 → 「1時間30分」「45分」
export function fmtMinJa(m) {
  const h = Math.floor(m / 60)
  return h > 0 ? `${h}時間${m % 60 > 0 ? `${m % 60}分` : ''}` : `${m}分`
}
