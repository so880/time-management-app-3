// ホームの「やること」と「予定」の面（案A。2026-12-07 依頼者の決定 1）。2列に並べ、1720×640 の窓で縦スクロールなしに収める
// - やること：左＝必須（解除の条件）と記録だけ、右＝習慣（解除の条件）。完了の丸を押すと確認してから弾ける（DoneButton）
// - 予定：左＝今日の予定、右＝今日の締め切り（シート）と予定の追加
// - シートの締め切りが近いものは「締め切り」の面（DeadlinePane.jsx）
// - 面の中はスクロールしない。入らない行は FitList が「ほか ○件 ›」にまとめる（やること＝全部の一覧のシート、予定＝今日のタブ）。
//   並べる順は、未完了を先に・締め切り（時刻）の近い順
import { useRef, useState } from 'react'
import { Check } from './parts.jsx'
import { confirmCheck, confirmComplete } from './model.js'
import { habitNeedMinutes } from '../../lib/constants.js'
import { habitStartedText, isHabitFull, isHabitStarted } from '../../lib/habitLevel.js'
import { inRangeAt, isPastAt } from '../../lib/schedule.js'
import { dueShort, showOnHome } from '../../lib/sheet.js'
import AddEventRow from './AddEventRow.jsx'
import HomeRow, { Dot } from './HomeRow.jsx'
import DoneButton from './DoneButton.jsx'
import { IconPlay } from './icons.jsx'
import FitList, { FitHead } from './FitList.jsx'
import Sheet from './Sheet.jsx'

// 締め切りの近い順（空は最後）。同じなら元の順
const byDue = (a, b) => (a.due || '9999').localeCompare(b.due || '9999')
// 時間帯の早い順（時間帯なしは最後）
const byStart = (a, b) => (a.start || '99:99').localeCompare(b.start || '99:99')

// やることの面の件数（タブのバッジ）：まだの必須・習慣・記録
export const todoOpenCount = (home, model) =>
  home.todo.mustOpen.length + model.openHabits.length + model.openRecords.length

export function SoftTodo({ home, model }) {
  const { gate, check, recordHabits, gateHabits, mustOpen, mustDone, leaving } = home.todo
  const startHabit = home.timer.start
  const { doneHabits, openHabits, doneRecords, openRecords, doneCount } = model
  const [showDone, setShowDone] = useState(false)
  const [allOpen, setAllOpen] = useState(false)   // 「ほか ○件 ›」で開く全部の一覧
  const moreRef = useRef(null)
  let n = 0
  // 完了の丸：確認してから完了にする（やめたら弾けない）
  const complete = (x) => async () => {
    if (!(await confirmComplete(x.title))) return false
    check(x.id, true)
    return true
  }
  const checkRow = (x, done, sub) => (
    <HomeRow key={x.id} i={n++} done={done || leaving.includes(x.id)} title={x.title} sub={sub}
             lead={<Dot kind={done || leaving.includes(x.id) ? 'ok' : 'open'} label={done ? '完了' : undefined} />}
             acts={done ? <button type="button" className="h2-ghost hd-press" data-ux="home.todo-undo" onClick={() => check(x.id, false)}>取り消す</button>
               : <DoneButton ux="home.todo-done" label={`${x.title} を完了にする`} onPress={complete(x)} disabled={leaving.includes(x.id)} />} />
  )
  const habitRow = (x) => {
    const done = isHabitFull(x) && !leaving.includes(x.id)
    const started = !done && isHabitStarted(x)
    const when = x.start && x.end ? `${x.start}–${x.end}` : `自由枠・${habitNeedMinutes(x)}分でタイマーが完了`
    return (
      <HomeRow key={x.id} i={n++} done={done} title={x.title}
               lead={<Dot kind={done ? 'ok' : started ? 'half' : 'open'} label={done ? '完了' : started ? '着手' : undefined} />}
               sub={done ? `${when}・完了` : started ? `${when}・${habitStartedText(x)}` : when}
               acts={!done && (
                 <button type="button" className="h2-rb play hd-press" data-ux="home.timer-start" onClick={() => startHabit(x)}
                         aria-label={`${x.title} を開始`} title="デスクトップのタイマー（小窓）で開始。規定時間で自動完了"><IconPlay /></button>
               )} />
    )
  }
  const empty = (t, key) => <p key={key} className="h2-empty">{t}</p>
  const mustTotal = mustOpen.length + mustDone.length
  const musts = [...mustOpen].sort(byDue)
  const habitsOpen = [...openHabits].sort(byStart)
  const recordsOpen = [...openRecords].sort(byStart)
  // 左の列（必須と記録だけ）の中身。all＝全部の一覧（完了したものも出す）
  const leftRows = (all) => [
    gate && gate.required.length === 0 && empty('今日の必須はありません', 'e-none'),
    gate && gate.required.length > 0 && mustOpen.length === 0 && !(all || showDone) && empty('必須はすべて完了しました', 'e-done'),
    ...musts.map((x) => checkRow(x, false, [x.tag, x.due ? `${x.due.slice(5).replace('-', '/')} 締め切り` : '今日の必須'].filter(Boolean).join('・'))),
    ...((all || showDone) ? mustDone.map((x) => checkRow(x, true, x.tag || '今日の必須')) : []),
    recordHabits.length > 0 && (
      <FitHead key="h-rec">
        <div className="h2-gh">記録だけ <span className="h2-gh-c">{doneRecords.length}/{recordHabits.length}</span>
          <span className="h2-gh-note">解除の条件には入りません</span></div>
      </FitHead>
    ),
    ...recordsOpen.map((x) => checkRow(x, false, `記録だけ${x.start && x.end ? `・${x.start}–${x.end}` : ''}・まだ`)),
    ...((all || showDone) ? doneRecords.map((x) => checkRow(x, true, '記録だけ')) : []),
    gate?.keyboardWeekly && <p key="kb" className="h2-empty">今週の3つ：{gate.keyboardWeekly}</p>,
  ]
  const rightRows = (all) => [
    gate && gateHabits.length === 0 && empty('今日は該当する習慣がありません', 'e-hnone'),
    gateHabits.length > 0 && openHabits.length === 0 && !(all || showDone) && empty('習慣はすべて完了しました', 'e-hdone'),
    ...habitsOpen.map(habitRow),
    ...((all || showDone) ? doneHabits.map(habitRow) : []),
  ]
  const mustHead = <div className="h2-gh">必須 <span className="h2-gate">解除の条件</span><span className="h2-gh-c">{mustDone.length}/{mustTotal}</span></div>
  const habitHead = (
    <div className="h2-gh">習慣 <span className="h2-gate">解除の条件</span><span className="h2-gh-c">{doneHabits.length}/{gateHabits.length}</span>
      <span className="h2-gh-note">タイマーで時間がたつと自動で完了</span></div>
  )
  const openAll = () => setAllOpen(true)
  return (
    <>
      <div className="h2-cols" ref={moreRef}>
        <div className="h2-col">
          {mustHead}
          <FitList ux="home.todo-more" onMore={openAll}>{leftRows(false)}</FitList>
        </div>
        <div className="h2-col">
          {habitHead}
          <FitList ux="home.todo-more" onMore={openAll}>{rightRows(false)}</FitList>
        </div>
      </div>
      {doneCount > 0 && (
        <div className="h2-foot">
          <button type="button" className="h2-foot-link hd-press" data-ux="home.todo-fold" onClick={() => setShowDone((v) => !v)} aria-expanded={showDone}>
            {showDone ? `完了した ${doneCount} 件を隠す` : `完了した ${doneCount} 件を表示`}
          </button>
        </div>
      )}
      <Sheet open={allOpen} onClose={() => setAllOpen(false)} originRef={moreRef} title="やること（全部）" wide>
        <div className="h2-all">
          <div className="h2-col">{mustHead}{leftRows(true)}</div>
          <div className="h2-col">{habitHead}{rightRows(true)}</div>
        </div>
      </Sheet>
    </>
  )
}

export function SoftSched({ home, model }) {
  const { sched, hm, kindLabel, toggleEvent } = model
  const [adding, setAdding] = useState(false)
  const view = home.sheet?.view
  const today = view?.today
  // 今日が締め切りのシートのやること（締め切りの面と同じ行。ここでは見るだけ）
  const dueToday = showOnHome(view) ? [...(view.today_tasks ?? []), ...(view.tier2 ?? [])]
    .filter((t) => t.name && t.due && t.due === today && !t.done)
    .sort((a, b) => (a.due_time || '99:99').localeCompare(b.due_time || '99:99')) : []
  // 済んでいない予定（いま・これから）を先に、時刻の順。終わった予定は後ろ
  const isPast = (b) => !!(b.start && b.end && !inRangeAt(hm, b) && isPastAt(hm, b)) || !!b.ev?.done
  const ordered = [...sched.filter((b) => !isPast(b)), ...sched.filter(isPast)]
  const toLife = () => home.onOpenPage('life')
  return (
    <div className="h2-cols">
      <div className="h2-col">
        <div className="h2-gh">今日の予定 <span className="h2-gh-c">{sched.length}</span></div>
        <FitList ux="home.sched-more" onMore={toLife}>
          {sched.length === 0 && <p key="e" className="h2-empty">今日の予定はありません</p>}
          {ordered.map((b, i) => {
            const cur = b.start && b.end && inRangeAt(hm, b)
            return (
              <HomeRow key={b.key} i={i} className={cur ? 'is-now' : ''} done={isPast(b)}
                       lead={<span className="h2-time">{b.allday ? '終日' : <>{b.start}<span>{b.end}</span></>}</span>}
                       title={<>{b.title}{cur && <span className="hm-cap tint u-ml8">いま</span>}</>}
                       sub={[kindLabel(b.kind), b.room, b.location].filter(Boolean).join('・') || null}
                       acts={b.ev && (
                         <Check checked={b.ev.done} label={`${b.title} を完了`}
                                onChange={b.ev.done ? (ev) => toggleEvent(b.ev)(ev.target.checked) : confirmCheck(b.title, toggleEvent(b.ev))} />
                       )} />
            )
          })}
        </FitList>
      </div>
      <div className="h2-col">
        <div className="h2-gh">今日の締め切り <span className="h2-gh-c">{dueToday.length}</span></div>
        <FitList ux="home.sched-more" onMore={() => home.onOpenPage('sheet')}>
          {dueToday.length === 0 && <p key="e" className="h2-empty">今日が締め切りのものはありません</p>}
          {dueToday.map((t, i) => (
            <HomeRow key={t.id} i={i} tone="orange" title={t.name} lead={<Dot />}
                     sub={<><span className="orange">{dueShort(t, today)}</span>（シート）</>} />
          ))}
        </FitList>
        <div className={'hds-add' + (adding ? ' is-open' : '')}><AddEventRow form={home.day} open={adding} setOpen={setAdding} /></div>
        <p className="h2-empty">別の日の予定はカレンダーから追加できます</p>
      </div>
    </div>
  )
}
