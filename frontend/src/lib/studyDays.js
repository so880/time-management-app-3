// 勉強した日の数え方（ほかの情報の「直近28日で ○日」。2026-12-07 依頼者の決定 7）
// 主にするのは「直近 n 日のうち勉強した日の数」（1日抜けても 0 に戻らない）。続いた日数（連続）は副に出す。
// minutesOf(ymd) はその日の数える分（席にいた時間）。表示だけで、解除の条件・達成率の計算には使わない
import { addDays, ymd } from './format.js'

export const RECENT_DAYS = 28

export function studyDaysIn(minutesOf, today, n = RECENT_DAYS) {
  const base = new Date(today + 'T00:00:00')
  let count = 0
  for (let i = 0; i < n; i++) if ((minutesOf(ymd(addDays(base, -i))) ?? 0) > 0) count++
  return count
}

// 続いた日数（今日がまだ 0 分なら昨日から数える）
export function streakOf(minutesOf, today) {
  let d = new Date(today + 'T00:00:00')
  if ((minutesOf(ymd(d)) ?? 0) <= 0) d = addDays(d, -1)
  let streak = 0
  while ((minutesOf(ymd(d)) ?? 0) > 0) { streak++; d = addDays(d, -1) }
  return streak
}
