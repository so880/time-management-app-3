// ホームの「やること」と「予定」。枠や区切り線ではなく、丸い行と余白で分ける
// 行は左へスワイプで「完了」「開始」、完了すると縮んで消える（SwipeRow）。表示されるときは少しずつ順に浮かび上がる
// まとまりごとに見出し（名前・件数・短い補足）を付ける（SoftGroup。依頼者が選んだ読みやすさの案 b）
import { useState } from 'react'
import { Check } from './parts.jsx'
import { confirmCheck, confirmComplete } from './model.js'
import { habitNeedMinutes } from '../../lib/constants.js'
import { habitStartedText, isHabitFull, isHabitStarted } from '../../lib/habitLevel.js'
import { inRangeAt, isPastAt } from '../../lib/schedule.js'
import SwipeRow from './SwipeRow.jsx'
import AddEventRow from './AddEventRow.jsx'
import { IconCalendar, IconCheck, IconChecklist, IconPencil, IconPlay, IconRepeat } from './icons.jsx'

// まとまり（必須・習慣・記録・予定）。1 枚の丸い面にまとめ、面の上に見出しと件数
// done/total を渡すと見出しの右に「完了 1/3」、count だけなら「3 件」
function SoftGroup({ id, title, shortNote, Icon, done, total, count, children }) {
  const hid = `hds-g-${id}`
  const tally = total > 0
    ? <span className="hds-gh-count" aria-label={`完了 ${done} / ${total}`}><span className="hds-gh-done">{done}</span>/{total}</span>
    : count > 0 ? <span className="hds-gh-count">{count} 件</span> : null
  return (
    <section className={'hds-group g-' + id + (total > 0 && done >= total ? ' is-complete' : '')} aria-labelledby={hid}>
      <header className="hds-gh">
        {Icon && <span className="hds-gh-ic" aria-hidden="true"><Icon /></span>}
        <h3 id={hid} className="hds-gh-t">{title}</h3>
        {tally}
        {shortNote && <p className="hds-gh-note">{shortNote}</p>}
      </header>
      <div className="hds-group-body">{children}</div>
    </section>
  )
}

function SoftRow({ as: Tag = 'div', lead, title, sub, trail, className = '', i = 0, ...rest }) {
  return (
    <Tag className={'hds-row' + (className ? ' ' + className : '')} style={{ '--i': i }} {...rest}>
      {lead && <span className="hds-row-lead">{lead}</span>}
      <span className="hds-row-body">
        <span className="hds-row-title">{title}</span>
        {sub && <span className="hds-row-sub">{sub}</span>}
      </span>
      {trail && <span className="hds-row-trail">{trail}</span>}
    </Tag>
  )
}

export function SoftTodo({ home, model }) {
  const { gate, check, recordHabits, gateHabits, mustOpen, mustDone, leaving } = home.todo
  const startHabit = home.timer.start
  const { doneHabits, openHabits, doneRecords, openRecords, doneCount } = model
  const [showDone, setShowDone] = useState(false)
  let n = 0
  const completeBySwipe = (x) => async () => {
    if (!(await confirmComplete(x.title))) return
    check(x.id, true)
  }
  const checkRow = (x, done, sub) => (
    <SwipeRow key={x.id} className="hds-swipe" leaving={leaving.includes(x.id)}
              actions={done ? [] : [{ label: '完了', tone: 'green', icon: <IconCheck />, onClick: completeBySwipe(x) }]}>
      <SoftRow as="label" i={n++} className={done ? 'is-done' : ''}
               lead={<Check checked={x.checked || leaving.includes(x.id)} label={x.title}
                            onChange={done ? (e) => check(x.id, e.target.checked) : confirmCheck(x.title, (on) => check(x.id, on))} />}
               title={x.title} sub={sub} />
    </SwipeRow>
  )
  const habitRow = (x) => {
    const done = isHabitFull(x) && !leaving.includes(x.id)
    const started = !done && isHabitStarted(x)
    const when = x.start && x.end ? `${x.start}–${x.end}` : `自由枠・${habitNeedMinutes(x)}分`
    return (
      <SwipeRow key={x.id} className="hds-swipe" leaving={leaving.includes(x.id)}
                actions={done ? [] : [{ label: '開始', tone: 'tint', icon: <IconPlay />, onClick: () => startHabit(x) }]}>
        <SoftRow i={n++} className={done ? 'is-done' : started ? 'is-started' : ''}
                 lead={done ? <span className="hm-dot-done" aria-label="完了"><IconCheck /></span>
                   : started ? <span className="hm-dot-started" aria-label="着手" />
                   : <span className="hm-dot-open" aria-hidden="true" />}
                 title={x.title}
                 sub={started ? `${when}・${habitStartedText(x)}` : when}
                 trail={!done && (
                   <button type="button" className="hds-pill hd-press" onClick={() => startHabit(x)}
                           title="デスクトップのタイマー（小窓）で開始。規定時間で自動完了"><IconPlay />開始</button>
                 )} />
      </SwipeRow>
    )
  }
  const empty = (t) => <p className="hds-empty">{t}</p>
  const mustTotal = mustOpen.length + mustDone.length
  return (
    <div className="hds-list">
      <SoftGroup id="must" title="必須" Icon={IconChecklist} done={mustDone.length} total={mustTotal}>
        {gate && gate.required.length === 0 && empty('今日の必須はありません')}
        {gate && gate.required.length > 0 && mustOpen.length === 0 && !showDone && empty('必須はすべて完了しました')}
        {mustOpen.map((x) => checkRow(x, false, [x.tag, x.due ? `${x.due.slice(5).replace('-', '/')} 締切` : ''].filter(Boolean).join('・') || null))}
        {showDone && mustDone.map((x) => checkRow(x, true, x.tag || null))}
      </SoftGroup>

      <SoftGroup id="habit" title="習慣" shortNote="タイマーで時間がたつと自動で完了"
                 Icon={IconRepeat} done={doneHabits.length} total={gateHabits.length}>
        {gate && gateHabits.length === 0 && empty('今日は該当する習慣がありません')}
        {gateHabits.length > 0 && openHabits.length === 0 && !showDone && empty('習慣はすべて完了しました')}
        {openHabits.map(habitRow)}
        {showDone && doneHabits.map(habitRow)}
      </SoftGroup>

      {recordHabits.length > 0 && (
        <SoftGroup id="record" title="記録" shortNote="解除の条件には入りません"
                   Icon={IconPencil} done={doneRecords.length} total={recordHabits.length}>
          {openRecords.map((x) => checkRow(x, false, `記録のみ${x.start && x.end ? `・${x.start}–${x.end}` : ''}`))}
          {showDone && doneRecords.map((x) => checkRow(x, true, '記録のみ'))}
        </SoftGroup>
      )}
      {doneCount > 0 && (
        <button type="button" className="hds-fold hd-press" onClick={() => setShowDone((v) => !v)} aria-expanded={showDone}>
          {showDone ? `完了した ${doneCount} 件を隠す` : `完了した ${doneCount} 件を表示`}
        </button>
      )}
      {gate?.keyboardWeekly && <p className="hds-empty">今週の3つ：{gate.keyboardWeekly}</p>}
    </div>
  )
}

export function SoftSched({ home, model }) {
  const { sched, hm, kindLabel, toggleEvent } = model
  const [adding, setAdding] = useState(false)
  return (
    <div className="hds-list">
      <SoftGroup id="sched" title="今日の予定" Icon={IconCalendar} count={sched.length}>
        {sched.length === 0 && <p className="hds-empty">今日の予定はありません</p>}
        {sched.map((b, i) => {
          const cur = b.start && b.end && inRangeAt(hm, b)
          const past = b.start && b.end && !cur && isPastAt(hm, b)
          return (
            <SoftRow key={b.key} i={i} className={'is-sched' + (past || b.ev?.done ? ' is-past' : '') + (cur ? ' is-now' : '')}
                     lead={<span className="hds-time">{b.allday ? '終日' : <>{b.start}<span>{b.end}</span></>}</span>}
                     title={<>{b.title}{cur && <span className="hm-cap tint">いま</span>}</>}
                     sub={[kindLabel(b.kind), b.room, b.location].filter(Boolean).join('・') || null}
                     trail={b.ev && (
                       <Check checked={b.ev.done} label={`${b.title} を完了`}
                              onChange={b.ev.done ? (ev) => toggleEvent(b.ev)(ev.target.checked) : confirmCheck(b.title, toggleEvent(b.ev))} />
                     )} />
          )
        })}
      </SoftGroup>
      <div className={'hds-add' + (adding ? ' is-open' : '')}><AddEventRow form={home.day} open={adding} setOpen={setAdding} /></div>
      <p className="hds-empty hds-foot-note">別の日の予定はカレンダーから追加できます</p>
    </div>
  )
}
