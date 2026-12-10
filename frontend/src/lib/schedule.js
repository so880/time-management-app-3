// 予定・時間帯の計算（ホーム・今日・カレンダーで同じものを使う）
import { hmToMin, weekdayIdx } from './format.js'

// ---- "HH:MM" の時間帯 ----
// "HH:MM" の比較だけで足りる（日をまたぐ時間帯は start > end）
export const inRangeAt = (hm, b) => (b.start <= b.end ? hm >= b.start && hm < b.end : hm >= b.start || hm < b.end)
// 今日のうちに終わった時間帯か（日をまたぐものは過ぎていない扱い）
export const isPastAt = (hm, b) => b.start <= b.end && b.end <= hm

// 開始・終了（0時からの分）→ [[開始, 終了], …]。日をまたぐものは 2 つに分ける。不正（null・負・同じ時刻）は空
export function toSpans(s, e) {
  if (s == null || e == null || s < 0 || e < 0 || s === e) return []
  return e > s ? [[s, e]] : [[s, 1440], [0, e]]
}

// 予定 1 件（start/end が "HH:MM"）→ toSpans。終日・時刻なしは空
export function itemSpans(it) {
  if (!it.start || !it.end || it.end === '終日') return []
  return toSpans(hmToMin(it.start), hmToMin(it.end))
}

// ---- /api/life/day の 1 日分 → 時刻順の 1 本の一覧 ----
// kind：schedule（時間割）/ event（単発の予定）/ google / sheet（シートの予定・締切）/ entry（手入力の実績）/ study（勉強アプリの記録）
// label：画面に出す種類の名前。Google・シートの終日は start=''・end='終日'
// シートの種類（予定タブの行＝event／やることの締切＝due）は sheetKind に残す（kind は上の種類に使うため）
// シートの締切は時刻があっても「時間帯」ではない（end を空にする：予定の時間・空き時間の計算に入れない）
export function normalizeDayItems(day) {
  const items = []
  for (const b of day?.schedule ?? []) items.push({ ...b, kind: 'schedule', label: '時間割' })
  for (const ev of day?.events ?? []) items.push({ ...ev, kind: 'event', label: '予定' })
  // Googleメインカレンダー（読み取り専用：削除・休講などの操作なし）
  for (const [i, g] of (day?.google ?? []).entries()) {
    items.push({
      ...g, id: 'g' + (g.id || i), kind: 'google', label: 'Google',
      category: 'Google', start: g.allday ? '' : g.start, end: g.allday ? '終日' : g.end,
    })
  }
  // シート（Google スプレッドシート）の予定タブの行とやることの締切（読み取り専用。2026-12-03）。
  // シートから写した Google の予定は本体が除いている（二重にしない）。予定タブの行は空き時間の計算で予定として扱う
  for (const [i, s] of (day?.sheet ?? []).entries()) {
    const due = s.kind === 'due'
    items.push({
      ...s, id: 'sh' + (s.id || i) + (due ? 'd' : ''), sheetId: s.id, kind: 'sheet', sheetKind: s.kind,
      label: due ? 'シート・締切' : 'シート', category: due ? '締切' : (s.category || '予定'),
      start: s.allday ? '' : s.start, end: s.allday ? '終日' : due ? '' : s.end,
    })
  }
  for (const en of day?.entries ?? []) items.push({ ...en, kind: 'entry', label: '実績' })
  for (const [i, st] of (day?.study ?? []).entries()) items.push({ ...st, id: st.id ?? 's' + i, kind: 'study', label: '勉強アプリ' })
  items.sort((a, b) => (a.start ?? '').localeCompare(b.start ?? ''))
  return items
}

// 記録（手入力の実績・勉強アプリの記録）か
export const isRecord = (it) => it.kind === 'entry' || it.kind === 'study'

// 時刻のある「予定」か（記録・睡眠・休講・終日は除く）
export const isPlan = (it) => !isRecord(it) && !!it.start && !!it.end && it.end !== '終日'
  && it.category !== '睡眠' && !it.cancelled

// ---- 勉強できる時間帯（settings.daily_routine）----
// 今日の「勉強できる時間帯」を [開始ms, 終了ms] のリストにする（本体の today_intervals_ms と同じ）
export function todayIntervalsMs(settings, now = new Date()) {
  const routine = settings.daily_routine ?? []
  const wd = weekdayIdx(now)
  const out = []
  for (const b of routine[wd] ?? []) {
    const sm = hmToMin(b.start ?? '09:00')
    const em = hmToMin(b.end ?? '22:00')
    if (sm == null || em == null) continue  // 形式が壊れた行は無視
    const s = new Date(now); s.setHours(0, sm, 0, 0)
    const e = new Date(now); e.setHours(0, em, 0, 0)
    if (e > s) out.push([s.getTime(), e.getTime()])
  }
  return out
}
