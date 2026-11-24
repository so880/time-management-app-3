// 「今日」タブ b の「予定」：空いている時間をひと目で分かるようにする（数字を見比べなくてよい）
// iPhone のカレンダーの「日」と同じ縦の時間軸（横の帯は時刻が分かりにくいため）
// - 左に毎時の時刻。起きている時間（睡眠の予定から。無ければ 6:00〜24:00）を、使える高さにちょうど収める（スクロールなし）
// - 予定はその時刻の位置に面で。空きは落ち着いた緑の面に「空き 2時間7分／07:30–09:37」
//   面が低くて文字が入らないときは、右の名前の列に、ぶつからないようにずらして書く
// - いまの位置に赤い線と時刻。過ぎた時間は暗く
// - 広い画面では右に「次の空き」「空き時間の一覧」「このあとの予定」。休講・削除はすべての予定のシートから
// 予定・実績のデータと休講・削除は LifeIos の ctx をそのまま使う
import { useRef, useState } from 'react'
import { fmtHM, fmtMinJa, hmToMin } from '../../lib/format.js'
import { isPlan } from '../../lib/schedule.js'
import { colorOf, KIND_COLOR, stackLabels, textColorOf, useElementHeight } from './dayModel.js'
import { Capsule, Note } from '../shared/parts.jsx'
import { IconChevronRight, IconList } from '../shared/icons.jsx'

const LABEL_H = 18     // 右の列の名前 1 行の高さ（px）
const INSIDE_MIN = 22  // これより高い面は中に名前を書く

// 縦の時間軸。高さ H(px) に起きている時間を収める
function DayColumn({ m, isToday, nowMin, H }) {
  const span = m.bed - m.wake || 1
  const k = H / span
  const y = (min) => (min - m.wake) * k
  const hours = []
  for (let h = Math.ceil(m.wake / 60); h * 60 <= m.bed; h++) hours.push(h)
  // 低い面の名前は右の列に。上から順に、重ならないように下へずらす（はみ出したら下から押し上げる）
  const side = []
  for (const g of m.gaps) {
    if (y(g.e) - y(g.s) < INSIDE_MIN) side.push({ key: 'g' + g.s, at: (y(g.s) + y(g.e)) / 2 - LABEL_H / 2, gap: g })
  }
  for (const [i, b] of m.busy.entries()) {
    if (y(b.e) - y(b.s) < INSIDE_MIN) side.push({ key: 'b' + i, at: (y(b.s) + y(b.e)) / 2 - LABEL_H / 2, b })
  }
  stackLabels(side, H, LABEL_H)
  const showNow = isToday && nowMin >= m.wake && nowMin <= m.bed
  return (
    <div className="fdv" style={{ height: H }}>
      <div className="fdv-hours" aria-hidden="true">
        {hours.map((h) => (
          <span key={h} style={{ top: y(h * 60) }} className={showNow && Math.abs(nowMin - h * 60) < 10 / k + 4 ? 'hide' : ''}>{h}:00</span>
        ))}
        {showNow && <span className="fdv-nowt" style={{ top: y(nowMin) }}>{fmtHM(nowMin)}</span>}
      </div>
      <div className="fdv-track">
        {hours.map((h) => <span key={h} className="fdv-line" style={{ top: y(h * 60) }} aria-hidden="true" />)}
        {m.gaps.map((g) => {
          const hgt = y(g.e) - y(g.s)
          return (
            <div key={'g' + g.s} className={'fdv-gap' + (m.focus && m.focus.s === g.s ? ' focus' : '') + (isToday && g.e <= nowMin ? ' past' : '')}
                 style={{ top: y(g.s), height: hgt }} title={`空き ${fmtMinJa(g.e - g.s)} ${fmtHM(g.s)}–${fmtHM(g.e)}`}>
              {hgt >= INSIDE_MIN && (
                <span className={'fdv-gap-t' + (hgt >= 40 ? ' two' : '')}><b>空き {fmtMinJa(g.e - g.s)}</b><em>{fmtHM(g.s)}–{fmtHM(g.e)}</em></span>
              )}
            </div>
          )
        })}
        {m.busy.map((b) => {
          const hgt = y(b.e) - y(b.s)
          return (
            <div key={`${b.it.kind}:${b.it.id ?? b.it.title}:${b.s}`} className={'fdv-blk' + (isToday && b.e <= nowMin ? ' past' : '') + (b.it.kind === 'notion' ? ' is-notion' : '')}
                 title={`${b.it.kind === 'notion' ? `[${b.it.label}] ` : ''}${b.it.title} ${b.it.start}〜${b.it.end}`}
                 style={{ top: y(b.s), height: Math.max(3, hgt), left: `${(b.lane / b.lanes) * 100}%`, width: `${100 / b.lanes}%`,
                          '--c': colorOf(b.it), '--ct': textColorOf(b.it) }}>
              {hgt >= INSIDE_MIN && <span><em>{b.it.start}</em>{b.it.title}</span>}
            </div>
          )
        })}
        {isToday && nowMin > m.wake && <div className="fdv-past" style={{ height: y(Math.min(nowMin, m.bed)) }} aria-hidden="true" />}
        {showNow && <div className="fdv-now" style={{ top: y(nowMin) }} aria-hidden="true" />}
      </div>
      <div className="fdv-side" aria-hidden="true">
        {side.map((l) => l.gap ? (
          <span key={l.key} className="fdv-sl gap" style={{ top: l.top }}>空き {fmtMinJa(l.gap.e - l.gap.s)}<em>{fmtHM(l.gap.s)}–{fmtHM(l.gap.e)}</em></span>
        ) : (
          <span key={l.key} className={'fdv-sl' + (l.b.it.kind === 'notion' ? ' is-notion' : '')} style={{ top: l.top, '--c': colorOf(l.b.it) }}>
            <i /><em>{l.b.it.start}</em>{l.b.it.title}
          </span>
        ))}
      </div>
    </div>
  )
}

// allRef・onAll：「すべて・休講・削除」のシートは横に滑る面の外（LifeSoft）で開く（位置がずれないように）
export default function FreeDay({ ctx, wide, allRef, onAll }) {
  const { items, isToday, nowMin, model: m } = ctx
  const allday = items.filter((it) => !it.start || it.end === '終日')
  const [gapsOpen, setGapsOpen] = useState(false)
  const f = m.focus

  // 縦の時間軸の高さ：広い画面は残りの高さぴったり（スクロールなし）、スマホは 1 分 0.9px
  const boxRef = useRef(null)
  const boxH = useElementHeight(boxRef)
  const H = !wide ? Math.round((m.bed - m.wake) * 0.9) : boxH == null ? 360 : Math.max(240, Math.floor(boxH) - 20)

  // このあとの予定（記録は入れない）
  const upcoming = items.filter(isPlan)
    .filter((it) => !isToday || (hmToMin(it.end) ?? -1) > nowMin)
    .sort((a, b) => a.start.localeCompare(b.start)).slice(0, 3)

  const hero = f ? (
    <div className={'fdy-hero ' + f.mode}>
      <p className="fdy-hero-k">{f.mode === 'now' ? 'いま空いています' : f.mode === 'next' ? '次の空き' : 'いちばん長い空き'}</p>
      <p className="fdy-hero-v sft-num">{f.mode === 'now' ? `〜${fmtHM(f.e)}` : `${fmtHM(f.s)}〜${fmtHM(f.e)}`}</p>
      <p className="fdy-hero-s">
        {f.mode === 'now' ? `あと ${fmtMinJa(f.e - nowMin)}` : fmtMinJa(f.e - f.s)}
        {f.mode === 'next' && `・${fmtMinJa(f.s - nowMin)}後から`}
      </p>
    </div>
  ) : (
    <div className="fdy-hero none"><p className="fdy-hero-k">{isToday ? 'このあとの空きはありません' : '空き時間はありません'}</p></div>
  )

  return (
    <div className={'fdy2' + (wide ? ' wide' : '')}>
      <div ref={boxRef} className="fdy2-col">
        <DayColumn m={m} isToday={isToday} nowMin={nowMin} H={H} />
      </div>
      <aside className="fdy2-side">
        {hero}
        {allday.length > 0 && <div className="fdy-allday">{allday.map((it) => <Capsule key={`${it.kind}:${it.id ?? it.title}`} tone={it.kind === 'notion' ? 'is-notion' : ''}>{it.title}</Capsule>)}</div>}
        <div className="fdy2-legend" aria-label="色の見方">
          <span><i style={{ background: KIND_COLOR.fixed }} />時間割</span>
          <span><i style={{ background: KIND_COLOR.event }} />予定</span>
          <span><i style={{ background: KIND_COLOR.habit }} />習慣</span>
          <span><i style={{ background: KIND_COLOR.rec }} />記録</span>
          <span><i className="free" />空き</span>
          {items.some((it) => it.kind === 'notion') && <span className="fdy2-legend-notion"><i className="notion" style={{ background: KIND_COLOR.notion }} />Notion</span>}
        </div>
        <section className="fdy2-sec" aria-label="空き時間">
          {/* 空き時間の一覧はふだんたたむ（押すとばねで開く） */}
          <button type="button" className="fdy2-gapsum" aria-expanded={gapsOpen} onClick={() => setGapsOpen(!gapsOpen)}>
            <span className="fdy2-gapsum-l">空き時間</span>
            <span className="fdy2-gapsum-v">{m.gaps.length ? `${m.gaps.length}つ・合計 ${fmtMinJa(m.freeTotal)}` : 'なし'}</span>
            <IconChevronRight className="fdy2-gapsum-chev" />
          </button>
          <div className={'fdy2-fold' + (gapsOpen ? ' open' : '')} inert={!gapsOpen} aria-hidden={!gapsOpen || undefined}>
          <ul className="fdy2-list">
            {m.gaps.map((g) => (
              <li key={g.s} className={'gap' + (f && f.s === g.s ? ' focus' : '') + (isToday && g.e <= nowMin ? ' past' : '')}>
                <span className="sft-num">{fmtHM(g.s)}–{fmtHM(g.e)}</span><b>{fmtMinJa(g.e - g.s)}</b>
              </li>
            ))}
          </ul>
          </div>
        </section>
        <section className="fdy2-sec" aria-label={isToday ? 'このあとの予定' : 'この日の予定'}>
          <h3 className="sft-gt"><span>{isToday ? 'このあとの予定' : 'この日の予定'}</span>
            <button ref={allRef} type="button" className="fdy2-all" onClick={onAll}><IconList />すべて・休講・削除</button>
          </h3>
          {upcoming.length === 0 && <Note>{isToday ? 'このあとの予定はありません。' : '予定はありません。'}</Note>}
          <ul className="fdy2-list">
            {upcoming.map((it, i) => (
              <li key={`${it.kind}-${it.id ?? i}`} className={it.kind === 'notion' ? 'is-notion' : undefined} style={{ '--c': colorOf(it) }}>
                <span className="sft-num">{it.start}–{it.end}</span><b className="t">{it.title}</b>
              </li>
            ))}
          </ul>
        </section>
      </aside>
    </div>
  )
}
