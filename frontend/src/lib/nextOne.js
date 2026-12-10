// ホームの「次の1つ」（ルーレット）の表示の形（React を使わない。__tests__/next-one.test.js）。2026-12-07 依頼者の決定 4
// 候補と段は本体の GET /api/roulette/pool・POST /api/roulette/roll の pool（backend/app/logic.py roulette_candidates）。
// 画面は並べて見せるだけで、決まり（段・重み・出さない行）を作り直さない
import { fmtMinJa } from './format.js'

const URGENT = ['期限切れ', '締切が今日']

// 1つの候補 → リールの面 { title, tag, tone, mm }
export function faceOf(it) {
  if (!it) return null
  const reasons = it.reasons ?? []
  const dl = it.days_left
  let tag = ''
  let tone = ''
  // 段①（今日の必須。同じ名前のシートの行にまとめたものを含む）は「今日の必須」
  if (it.kind === 'must' || it.stage === 1) { tag = '今日の必須'; tone = 'orange' }
  else if (reasons.includes('期限切れ') || (dl != null && dl < 0)) { tag = '期限切れ'; tone = 'red' }
  else if (reasons.includes('締切が今日') || dl === 0) { tag = '今日締め切り'; tone = 'orange' }
  // 段②で締め切りが今日ではないもの（やる日が今日・1日の上限超え）は締め切りと読み違えない「今日やる」
  else if (it.kind === 'sheet' && it.stage === 2) { tag = '今日やる'; tone = 'blue' }
  else if (dl === 1) { tag = '明日締め切り'; tone = 'blue' }
  else if (dl != null) { tag = `あと${dl}日`; tone = '' }
  else if (it.kind !== 'empty') { tag = '締め切りなし'; tone = '' }
  let mm = ''
  if (!reasons.some((r) => URGENT.includes(r))) {
    if (typeof it.today_min === 'number' && it.today_min > 0) mm = `今日は ${fmtMinJa(it.today_min)}`
    else if (typeof it.per_day === 'number') mm = `${it.stage === 2 ? '今日は' : '1日あたり'} ${fmtMinJa(Math.ceil(it.per_day))}`
  }
  return { title: it.title, tag, tone, mm }
}

// 「締め切りが近いもの 4件から（なくなったら 今週 → 先のもの。締め切りなしは最後だけ）」
export function stageNote(pool) {
  if (!pool) return ''
  if (!pool.stage) return '出せるものがありません（その他 › ルーレット項目・シートで足せます）'
  const later = (pool.stages ?? []).filter((s) => s.stage > pool.stage && s.stage < 5 && s.count > 0).map((s) => s.label)
  const tail = pool.stage === 5 ? 'ほかに出せるものがないので、締め切りのないものから出しています'
    : `なくなったら${later.length ? ` ${later.join(' → ')}` : ' 次の段'}。締め切りなしは最後だけ`
  return `${pool.label} ${pool.count}件から（${tail}）`
}
