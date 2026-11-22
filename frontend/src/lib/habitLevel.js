// 習慣の今日の段階（表示用）。本体の /api/todo/today・/api/gate/status の習慣の行をそのまま読む
// - full：完了（タイマーで規定時間以上。チェックで済ませた「記録だけ」の習慣もここ）
// - min ：着手（今日の計測の合計が5分以上・規定時間未満。完了ではなく、解除の条件も満たさない。2026-11-08 依頼者の決定）
// - open：まだ
// 解除の条件として満たしたかは本体の done（h.done）をそのまま使う（ここでは数え方を変えない）
import { habitNeedMinutes } from './constants.js'

export function habitLevel(h) {
  if (!h) return 'open'
  if (h.level === 'min' && (h.checked || h.done)) return 'min'
  if (h.done || (h.checked && h.level === 'full')) return 'full'
  return 'open'
}

export const isHabitFull = (h) => habitLevel(h) === 'full'
export const isHabitStarted = (h) => habitLevel(h) === 'min'

// 着手の説明。習慣の完了は「今日の PC のタイマーの計測の合計が規定時間以上」（backend quota.auto_complete_habit_by_study）。
// 本体の done_minutes（今日の合計）から残りの分を出す。無い（古い本体）ときは規定時間だけを書く
export function habitStartedText(h) {
  const need = habitNeedMinutes(h)
  const got = typeof h?.done_minutes === 'number' ? h.done_minutes : null
  return got != null ? `着手・今日 ${got}分（今日あと${Math.max(0, need - got)}分の計測で完了）` : `着手（今日の計測の合計${need}分で完了）`
}
