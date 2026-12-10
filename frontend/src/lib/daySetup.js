// 起動時の「やることを決める」画面（fullscreen/DaySetup.jsx）の決まり
// 本体の day_setup（backend/app/todo_api.py）と同じ決まり：締切が今日・明日・期限切れ → 必須に固定
import { daysBetween } from './format.js'

// 締切が近い（今日・明日・期限切れ）→ 必須に固定。tomorrow は本体の setup.tomorrow
export const isForced = (row, tomorrow) => !!row.due && row.due <= tomorrow

// 今日の必須になる行か（名前が空の行は数えない）
export const isMustRow = (row, tomorrow) => isForced(row, tomorrow) || !!row.must

export function dueLabel(due, today) {
  if (!due) return ''
  const n = daysBetween(today, due)
  if (n < 0) return `期限切れ（${-n}日前）`
  if (n === 0) return '今日が締切'
  if (n === 1) return '明日が締切'
  return `あと${n}日`
}

// 行を表示のまとまりに分ける
// - forced：締切が近い（自動で必須）
// - must：ほかに今日の必須にするもの（昨日までの残り・自分で足したもの）
// - rest：必須にしないもの（締切がまだ先のルーレット項目など）
export function groupRows(rows, tomorrow) {
  const forced = []
  const must = []
  const rest = []
  for (const r of rows) {
    if (isForced(r, tomorrow)) forced.push(r)
    else if (r.must) must.push(r)
    else rest.push(r)
  }
  return { forced, must, rest }
}

export const countMust = (rows, tomorrow) => rows.filter((r) => r.title.trim() && isMustRow(r, tomorrow)).length
export const countRoulette = (rows) => rows.filter((r) => r.title.trim() && r.due).length
