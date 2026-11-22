// 「今日」タブの「記録」：その日に何をしていたかを縦の時間軸で
// 以前のタイムライン：横向き・0〜24時を 4 本の帯（予定／実績／PC／在席）に並べ、名前は省略されて読めず、
//   帯が何を表すかの説明も合計も無かった（PC と在席は細い縦線の束にしか見えない）
// 作り直し：「予定」と同じ縦の時間軸で、列ごとに見出しと合計を付ける
//   予定（時間割・予定・習慣）｜ 記録した時間（タイマー・手入力）｜ PC を使っていた時間 ｜ カメラで席にいた時間
//   → 予定どおりに過ごせたかを横に見比べるための画面。名前は棒の右に必ず書く（重なるときは下へずらし、時刻を付ける）
// データは LifeIos の ctx（/api/life/day と /api/presence/day）をそのまま使う
import { useRef } from 'react'
import { fmtHM, fmtMinJa, hmToMin } from '../../lib/format.js'
import { isRecord, toSpans } from '../../lib/schedule.js'
import { colorOf, KIND_COLOR, stackLabels, useElementHeight } from './dayModel.js'
import { appName } from './DaySummary.jsx'

const PC_COLOR = 'var(--tl-pc)'   // 色は tokens.css の --tl-*（予定・カレンダーと同じ色の決まり）
const SEAT_COLOR = 'var(--tl-seat)'
const LH = 18            // 名前 1 行の高さ（px）
const PC_JOIN = 10       // PC の記録はこの分数より短い切れ目をつなげて 1 本にする

// 名前の置き場所：入りきらないときは長いものを優先して入るだけ選び、棒の上端にそろえて重ならないように置く
export function placeLabels(bars, y, H) {
  const cand = bars.filter((b) => b.label).map((b) => ({ b, at: y(b.s) }))
  const cap = Math.max(1, Math.floor(H / LH))
  const chosen = cand.length > cap ? [...cand].sort((a, b) => (b.b.e - b.b.s) - (a.b.e - a.b.s)).slice(0, cap) : cand
  return stackLabels(chosen, H, LH)
}

export function buildColumns({ items, day, presence, dayStartMs, m }) {
  // 1) 予定（睡眠・休講は除く）
  const plan = []
  for (const it of items) {
    if (isRecord(it) || it.category === '睡眠' || it.cancelled || !it.start || it.end === '終日') continue
    for (const [s, e] of toSpans(hmToMin(it.start), hmToMin(it.end))) {
      plan.push({ s, e, color: colorOf(it), label: it.title, time: it.start, notion: it.kind === 'notion' })
    }
  }
  // 2) 記録した時間（手入力の実績＋勉強の記録）
  const rec = []
  for (const it of items) {
    if (!isRecord(it)) continue
    for (const [s, e] of toSpans(hmToMin(it.start), hmToMin(it.end))) {
      rec.push({ s, e, color: KIND_COLOR.rec, label: it.title || it.category, time: it.start })
    }
  }
  // 3) PC を使っていた時間（短い切れ目はつなげ、いちばん長く使ったアプリの名前を付ける）
  const pc = []
  for (const p of [...(day?.pc ?? [])].sort((a, b) => a.start_ts - b.start_ts)) {
    const s = Math.max(0, (p.start_ts * 1000 - dayStartMs) / 60000)
    const e = Math.min(1440, (p.end_ts * 1000 - dayStartMs) / 60000)
    if (e <= s) continue
    const app = String(p.app || '').toLowerCase().replace(/\.exe$/, '')
    // 使った分数は 1 件ごとに分の切り捨て（本体の /api/life/summary の PC 合計と同じ数え方）
    const used = Math.floor((p.end_ts - p.start_ts) / 60)
    const last = pc[pc.length - 1]
    if (last && s - last.e < PC_JOIN) { last.e = Math.max(last.e, e); last.apps[app] = (last.apps[app] || 0) + used } else pc.push({ s, e, apps: { [app]: used } })
  }
  for (const b of pc) {
    const top = Object.entries(b.apps).sort((a, c) => c[1] - a[1])[0]?.[0]
    b.used = Object.values(b.apps).reduce((a, v) => a + v, 0)  // つないだ切れ目は数えない（まとめの「PC」の合計と同じ数え方）
    b.color = PC_COLOR
    b.time = fmtHM(Math.round(b.s))
    if (b.e - b.s >= 20) b.label = `${appName(top)}${Object.keys(b.apps).length > 1 ? ' など' : ''}`
  }
  // 4) カメラ：席にいた（はっきり）／席にいなかった（うすく）。カメラを使わない時間（授業・夜など）は何も出ない
  const seat = []
  for (const bl of presence?.blocks ?? []) {
    for (const [s, e] of toSpans(hmToMin(bl.start), hmToMin(bl.end))) {
      const here = bl.status === 'P'
      seat.push({ s, e, color: SEAT_COLOR, faint: !here, time: bl.start,
                  label: here ? (e - s >= 10 ? '席にいた' : '') : (e - s >= 60 ? '席にいなかった' : '') })
    }
  }
  const sum = (arr) => Math.round(arr.reduce((a, b) => a + (b.used ?? (b.e - b.s)), 0))
  const cols = [
    { key: 'plan', name: '予定', sub: plan.length ? `${plan.length}件` : 'なし', bars: plan },
    { key: 'rec', name: '記録した時間', sub: rec.length ? `合計 ${fmtMinJa(sum(rec))}` : 'なし', bars: rec },
    { key: 'pc', name: 'PC を使っていた', sub: pc.length ? `合計 ${fmtMinJa(sum(pc))}` : '記録なし', bars: pc },
  ]
  if (presence?.enabled) {
    cols.push({ key: 'seat', name: 'カメラで席にいた', sub: seat.length ? `合計 ${fmtMinJa(sum(seat.filter((b) => !b.faint)))}` : '記録なし', bars: seat })
  }
  // 表示する範囲：起きている時間＋記録のある時間（毎時ちょうどに切り上げ）
  let lo = m.wake; let hi = m.bed
  for (const c of cols) for (const b of c.bars) { lo = Math.min(lo, b.s); hi = Math.max(hi, b.e) }
  lo = Math.max(0, Math.floor(lo / 60) * 60); hi = Math.min(1440, Math.ceil(hi / 60) * 60)
  return { cols, lo, hi }
}

export default function RecordDay({ ctx, wide }) {
  const { items, day, presence, date, isToday, nowMin, model: m } = ctx
  const dayStartMs = new Date(date + 'T00:00:00').getTime()
  const { cols, lo, hi } = buildColumns({ items, day, presence, dayStartMs, m })

  const boxRef = useRef(null)
  const boxH = useElementHeight(boxRef)
  const H = !wide ? Math.round((hi - lo) * 0.9) : boxH == null ? 360 : Math.max(240, Math.floor(boxH) - 12)

  const k = H / Math.max(60, hi - lo)
  const y = (min) => (min - lo) * k
  const step = k * 60 >= 22 ? 1 : 2
  const hours = []
  for (let h = lo / 60; h * 60 <= hi; h += step) hours.push(h)
  const showNow = isToday && nowMin >= lo && nowMin <= hi

  return (
    <div className={'rcd' + (wide ? ' wide' : '')} style={{ '--cols': cols.length }}>
      <p className="rcd-lead">予定と、実際に記録された時間を、同じ時刻の高さに並べています。</p>
      <div className="rcd-head">
        <span />
        {cols.map((c) => (
          <p key={c.key} className="rcd-h"><b>{c.name}</b><span className="sft-num">{c.sub}</span></p>
        ))}
      </div>
      <div ref={boxRef} className="rcd-box">
        <div className="rcd-grid" style={{ height: H }}>
          <div className="rcd-hours" aria-hidden="true">
            {hours.map((h) => (
              <span key={h} style={{ top: y(h * 60) }} className={showNow && Math.abs(nowMin - h * 60) < 12 / k + 6 ? 'hide' : ''}>{h}:00</span>
            ))}
            {showNow && <span className="rcd-nowt" style={{ top: y(nowMin) }}>{fmtHM(nowMin)}</span>}
          </div>
          {cols.map((c) => {
            const labels = placeLabels(c.bars, y, H)
            return (
              <div key={c.key} className={'rcd-col ' + c.key} aria-label={c.name}>
                {hours.map((h) => <span key={h} className="rcd-line" style={{ top: y(h * 60) }} aria-hidden="true" />)}
                {c.bars.map((b) => (
                  <div key={`${b.s}:${b.e}:${b.label ?? ''}`} className={'rcd-bar' + (b.faint ? ' faint' : '') + (b.notion ? ' is-notion' : '')} title={`${b.label || c.name} ${fmtHM(Math.round(b.s))}–${fmtHM(Math.round(b.e))}（${fmtMinJa(Math.round(b.e - b.s))}）`}
                       style={{ top: y(b.s), height: Math.max(2, y(b.e) - y(b.s)), '--c': b.color }} />
                ))}
                {labels.map((l) => (
                  <span key={`${l.b.s}:${l.b.label ?? ''}`} className={'rcd-lbl' + (l.b.faint ? ' faint' : '') + (l.b.notion ? ' is-notion' : '')} style={{ top: l.top }}>
                    <em className="sft-num">{l.b.time}</em>{l.b.label}<i className="sft-num">{fmtMinJa(Math.round(l.b.used ?? (l.b.e - l.b.s)))}</i>
                  </span>
                ))}
                {c.bars.length === 0 && <span className="rcd-none">この日は{c.key === 'plan' ? '予定' : '記録'}がありません</span>}
              </div>
            )
          })}
          {showNow && <div className="rcd-now" style={{ top: y(nowMin) }} aria-hidden="true" />}
        </div>
      </div>
    </div>
  )
}
