// スマホ・iPad から開いたときの画面の選び方と、スマホのホームの表示の計算（純粋な関数。テスト：__tests__/phone-view.test.js）
// - remote（Tailscale 経由で開いた：GET /api/remote/info の remote）で、幅が狭ければ「スマホのホーム」（screens/phone/PhoneHome.jsx）
// - 幅が広い（iPad）・PC の中では、今までの画面（IosShell）
// - URL の ?view=phone / ?view=full、または本人が画面で選んだもの（保存した値）がいちばん強い

export const PHONE_MAX_WIDTH = 700   // これより狭ければスマホ（iPhone の縦・横どちらも）。iPad の縦（768〜1024）は広い側
export const VIEW_KEY = 'fc-view'

export function pickView({ remote, width, query = '', saved = '' }) {
  const q = new URLSearchParams(query).get('view')
  if (q === 'phone' || q === 'full') return q
  if (saved === 'phone' || saved === 'full') return saved
  if (!remote) return 'full'
  return width < PHONE_MAX_WIDTH ? 'phone' : 'full'
}

// "HH:MM" → 0時からの分（読めなければ null）
export function toMin(hm) {
  const m = /^(\d{1,2}):(\d{2})$/.exec(hm || '')
  return m ? Number(m[1]) * 60 + Number(m[2]) : null
}

// 予定の今の状態：'allday'（終日）／'past'（終わった）／'now'（いま）／'next'（これから）
export function scheduleState(item, nowHM) {
  const s = toMin(item.start)
  const e = toMin(item.end)
  const n = toMin(nowHM)
  if (s == null || n == null) return 'allday'
  if (e != null && e <= s && n < e) return 'now'          // 前の日からの続き（23:00〜06:30 の朝 05:00）
  const end = e == null ? s : (e <= s ? e + 1440 : e)   // 日をまたぐ予定（23:00〜01:00）
  if (n >= end) return 'past'
  if (n >= s) return 'now'
  return 'next'
}

// 期限までの日数の言い方
export function dueLabel(daysLeft) {
  if (daysLeft == null) return ''
  if (daysLeft < 0) return `${-daysLeft}日過ぎ`
  if (daysLeft === 0) return '今日まで'
  if (daysLeft === 1) return '明日まで'
  return `${daysLeft}日後まで`
}

// 経過秒 → "12:05" / "1:02:05"
export function clockText(sec) {
  const s = Math.max(0, Math.floor(sec || 0))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, '0')
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}

// 急ぎのやること：まだ終わっていない必須・解放の条件に入る習慣と、期限の近いルーレット項目
export function urgentItems(summary) {
  if (!summary) return { must: [], habits: [], due: [] }
  return {
    must: (summary.must || []).filter((m) => !m.done),
    habits: (summary.habits || []).filter((h) => !h.done && !h.record_only),
    due: summary.due || [],
  }
}

// 解除まであと何件（必須と習慣の残り）
export function remainingCount(summary) {
  const u = urgentItems(summary)
  return u.must.length + u.habits.length
}
