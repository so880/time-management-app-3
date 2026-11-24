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
// Notion の作業予定に今日が入っている項目（workIds の asg_id）は「今日やる予定のもの」に出すので、must・rest には入れない
export function groupRows(rows, tomorrow, workIds = new Set()) {
  const forced = []
  const must = []
  const rest = []
  for (const r of rows) {
    if (isForced(r, tomorrow)) forced.push(r)
    else if (r.asg_id && workIds.has(r.asg_id)) continue
    else if (r.must) must.push(r)
    else rest.push(r)
  }
  return { forced, must, rest }
}

export const countMust = (rows, tomorrow) => rows.filter((r) => r.title.trim() && isMustRow(r, tomorrow)).length
export const countRoulette = (rows) => rows.filter((r) => r.title.trim() && r.due).length

// 作業予定の1件 w が今どうなっているか：{ row, on, forced }
export function workState(rows, w, tomorrow) {
  const row = rows.find((r) => r.asg_id === w.asg_id) ?? null
  const forced = row ? isForced(row, tomorrow) : !!w.forced
  return { row, forced, on: forced || !!row?.must }
}

// 作業予定の1件を必須に入れる／外す（新しい rows を返す）。
// 行があればその必須を切り替え、無ければ足す（外すときは足した行を消す）。締切が近いものは変えない
export function toggleWork(rows, w, on, tomorrow) {
  const { row, forced } = workState(rows, w, tomorrow)
  if (forced) return rows
  if (row) {
    if (!on && row.source === 'notion_work') return rows.filter((r) => r !== row)
    return rows.map((r) => (r === row ? { ...r, must: on } : r))
  }
  if (!on) return rows
  return [...rows, {
    key: `w${w.asg_id}`, source: 'notion_work', title: w.title, tag: w.tag || '', due: w.due || '',
    must: true, forced: false, asg_id: w.asg_id, notion: true, from_date: '',
  }]
}

// 作業予定の期間・時刻の表示（「10:00〜11:30」「11/8〜11/12」「終日」）
export function workWhen(w, fmtMD) {
  if (!w.allday && w.start) return `${w.start}〜${w.end || ''}`
  if (w.plan_start && w.plan_end && w.plan_start !== w.plan_end) return `${fmtMD(w.plan_start)}〜${fmtMD(w.plan_end)}`
  return '終日'
}
