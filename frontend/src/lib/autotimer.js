// ⏱ 自動のタイマー（2026-11-19 依頼者の決定）の画面の文と選択肢（React を使わない。__tests__/autotimer.test.js）
// 本体（services/autotimer）がカメラと PC の様子から自動で始め・止めた計測は「保留」で、答えるまで何にも数えない。
// 答え：勉強 → 今日の勉強時間に／今日の習慣 → その習慣の時間に（どちらも席にいた分だけ）／勉強ではなかった → 数えない。
// その日のうちに答えなかった分は数えない。答えられるのは PC の中から（スマホからは本体が 403）

// 保留の見出し「10:05〜10:47・42分」
export function pendingTitle(p) {
  if (!p) return ''
  return `${p.start_hm ?? ''}〜${p.end_hm ?? ''}・${Number(p.minutes) || 0}分`
}

// 保留の説明「止めた理由：スマホを見ていた・数えるのは席にいた 40分」
export function pendingNote(p) {
  if (!p) return ''
  const parts = []
  if (p.reason_label) parts.push(`止めた理由：${p.reason_label}`)
  if (typeof p.credited_estimate === 'number') parts.push(`数えるのは席にいた ${p.credited_estimate}分`)
  return parts.join('・')
}

// 答えのボタン [{ key, label, choice, habit }]：勉強・今日の習慣（それぞれ）・勉強ではなかった
export function answerChoices(habits) {
  const list = [{ key: 'study', label: '勉強', choice: 'study', habit: '' }]
  for (const h of habits ?? []) {
    if (typeof h === 'string' && h.trim()) list.push({ key: `habit:${h}`, label: h, choice: 'habit', habit: h })
  }
  list.push({ key: 'no', label: '勉強ではなかった', choice: 'no', habit: '' })
  return list
}

// 答えたあとの知らせ
export function answerText(choice, habit, res) {
  if (choice === 'no') return '勉強ではなかった分として、数えませんでした'
  const name = choice === 'habit' ? habit : '勉強'
  const mins = Number(res?.credited_minutes) || 0
  return mins > 0 ? `「${name}」として ${mins}分を数えました` : `「${name}」：席にいた分が無いので、数えませんでした`
}

// 最近の答えの1行「10:05〜10:47 勉強（40分）」
const STATUS_TEXT = { study: '勉強', no: '勉強ではなかった', expired: '答えなかった（数えません）' }
export function recentText(p) {
  if (!p) return ''
  const what = p.status === 'habit' ? (p.habit || '習慣') : (STATUS_TEXT[p.status] ?? p.status)
  const counted = (p.status === 'study' || p.status === 'habit') ? `（${Number(p.credited) || 0}分）` : ''
  return `${p.start_hm ?? ''}〜${p.end_hm ?? ''} ${what}${counted}`
}
