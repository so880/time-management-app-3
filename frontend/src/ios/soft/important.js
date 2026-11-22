// 大事な予定（締切・人と会う・予約・単発の予定）の見分け方。カレンダーと
// その他の就活ウィジェットで同じものを使う（予定の名前の言葉で判定する）
// 判定は純粋な関数（importantOf・pickDefault）。「人と会う」の言葉は本体の決まり（/api/policy）から作る：useMeetPattern
import { useMemo } from 'react'
import { POLICY_FALLBACK } from '../../lib/constants.js'
import { usePolicy } from '../../lib/sharedPoll.js'

// ---- b：大事な予定だけを選ぶ ----
// 種類：締切／人と会う（面接・面談・説明会など）／予約／単発の予定。決まりきった予定（習慣・食事・睡眠・授業）は外す
export const IMP = {
  // 色は tokens.css の --tl-*（今日の予定・記録と同じ色の決まり。「予定」は今日の予定と同じ色）
  due: { label: '締切', color: 'var(--tl-due)' },
  meet: { label: '人と会う', color: 'var(--tl-meet)' },
  resv: { label: '予約', color: 'var(--tl-resv)' },
  once: { label: '予定', color: 'var(--tl-event)' },
}
const RE_DUE = /締切|〆切|締め切り|期限|提出/
// 「人と会う」の言葉：本体の面接などの特例の種類（/api/policy の exempt_kinds）＋画面だけで使う言葉
const MEET_WORDS = ['イベント', '登壇', 'ミーティング', 'MTG', '打ち合わせ', '会う', '飲み', '食事会', 'ランチ', '懇親']
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
export const meetPattern = (exemptKinds) => new RegExp([...exemptKinds, ...MEET_WORDS].map(escapeRe).join('|'))
// /api/policy を読み終わるまで（・読めない古い本体）だけ使う予備
const RE_MEET_FALLBACK = meetPattern(POLICY_FALLBACK.exempt_kinds)
// 画面の部品から：本体の決まりで作った「人と会う」の言葉
export function useMeetPattern() {
  const kinds = usePolicy().exempt_kinds
  return useMemo(() => meetPattern(kinds), [kinds])
}
const RE_RESV = /予約|美容室|美容院|歯医者|歯科|病院|クリニック|整体|眼科|皮膚科|wax|ネイル/i
const RE_ROUTINE = /朝食|朝飯|昼食|昼飯|夕食|夕飯|睡眠|風呂|身支度|習慣|勉強|筋トレ|移動/
function typeOf(title, RE_MEET) {
  if (RE_DUE.test(title)) return 'due'
  if (RE_MEET.test(title)) return 'meet'
  if (RE_RESV.test(title)) return 'resv'
  return 'once'
}
// 【…】の印を外し、「→ 完了済み」などの後ろ書きは「済」にする
function cleanTitle(t) {
  const m = t.match(/^【([^】]*)】\s*/)
  const tag = m ? m[1] : ''
  let title = m ? t.slice(m[0].length) : t
  const done = /→.*(済|完了)/.test(title)
  title = title.replace(/\s*→.*$/, '')
  return { title, tag, done }
}
// d：/api/life/calendar の 1 日分。reMeet：「人と会う」の言葉（useMeetPattern）
export function importantOf(d, reMeet = RE_MEET_FALLBACK) {
  const RE_MEET = reMeet
  const out = []
  for (const a of d.assignments) {
    out.push({ key: 'a' + a.id, type: 'due', title: a.title, tag: a.category, done: !!a.done, time: '' })
  }
  for (const ev of d.events) {
    if (RE_ROUTINE.test(ev.title)) continue
    out.push({ key: 'e' + ev.id, type: typeOf(ev.title, RE_MEET), title: ev.title, tag: ev.category, done: !!ev.done, time: ev.start || '' })
  }
  for (const [i, g] of (d.google ?? []).entries()) {
    const c = cleanTitle(g.title)
    // 大学の授業（【大学】で締切・試験・発表・対面必須でないもの）と決まりきった予定は出さない
    if (c.tag === '大学' && !RE_DUE.test(g.title) && !/発表|試験|テスト|対面必須/.test(g.title)) continue
    if (RE_ROUTINE.test(c.title) && !RE_MEET.test(c.title)) continue
    const type = RE_DUE.test(c.tag) || RE_DUE.test(c.title) ? 'due'
      : /面接|面談|就活/.test(c.tag) || RE_MEET.test(c.title) ? 'meet' : typeOf(c.title, RE_MEET)
    out.push({ key: 'g' + (g.id || i), type, title: c.title, tag: c.tag, done: c.done, time: g.allday ? '' : g.start || '' })
  }
  // Notion の予定（作業予定とルーティンは大事な予定に数えない）。種類「締切」は締切、「面接・面談」は人と会う
  for (const n of d.notion ?? []) {
    if (n.origin === 'work' || n.kind === 'ルーティン' || RE_ROUTINE.test(n.title)) continue
    const type = n.kind === '締切' || RE_DUE.test(n.title) ? 'due' : n.kind === '面接・面談' ? 'meet' : typeOf(n.title, RE_MEET)
    out.push({ key: 'n' + n.id, type, title: n.title, tag: n.kind, done: !!n.done, time: n.allday ? '' : n.start || '', src: 'notion' })
  }
  for (const j of d.jobs ?? []) {
    const label = `${j.company || ''} ${j.label || ''}`.trim()
    out.push({ key: 'j' + j.id, type: RE_DUE.test(label) ? 'due' : 'meet', title: label, tag: '就活', done: j.status === '内定', time: j.start || '' })
  }
  return out.sort((a, b) => (a.time || '00').localeCompare(b.time || '00'))
}
export function pickDefault(days, todayStr, reMeet = RE_MEET_FALLBACK) {
  const has = (d) => importantOf(d, reMeet).some((x) => !x.done)
  const inMonth = days.some((d) => d.date === todayStr)
  const from = inMonth ? todayStr : days[0]?.date
  const hit = days.find((d) => d.date >= from && has(d))
  return hit ? hit.date : (inMonth ? todayStr : days[0]?.date)
}

