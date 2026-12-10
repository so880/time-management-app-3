// ホーム 案A「次の1つ」（2026-12-07 依頼者の決定 1）。広い横画面（1720×640）で縦スクロールなし
// - 見出し：日付・状態のカプセル（Island：押すと解除の条件の一覧）・解除の条件の短い札・ほかの情報（今までどおり）
// - 左 600px：いま（計測の小さな面・砂時計）→ 次の1つ（ルーレットを1行に縮めたもの）→ 今日の勉強（満ちる棒）
//   （依頼者の苦情「左の3分の2以上が計測に使われているのが無駄」から、計測は小さな面にした：決定 5）
// - 右：「やること｜締め切り｜予定」の切り替え（つまみがばねで滑る）。中身は2列
// - 狭い画面（スマホ 390）は1列に積み、タブの入れ物の中だけが縦に動く
// データと操作は HomeIos.jsx の home（todo・timer・roulette・study・day・sheet のまとまり）をそのまま使う
import { useMemo, useRef, useState } from 'react'
import { homeModel } from './model.js'
import DirSheets from './DirSheets.jsx'
import Island from './Island.jsx'
import RollingNumber from './RollingNumber.jsx'
import HomeTabs from './HomeTabs.jsx'
import { NowCard, StudyCard } from './HomeCards.jsx'
import NextOne from './NextOne.jsx'
import DeadlinePane, { deadlineRows } from './DeadlinePane.jsx'
import { SoftTodo, SoftSched, todoOpenCount } from './SoftLists.jsx'
import { CondList, CondStrip } from './UnlockConds.jsx'
import { condModel } from './unlockConds.js'
import { isPastAt } from '../../lib/schedule.js'
import { IconChevronRight, IconLock, IconLockOpen, IconStop, IconWindow } from './icons.jsx'
import AutoTimerPending from './AutoTimerPending.jsx'
import SheetAsks from '../shared/SheetAsks.jsx'
import SheetComplete from '../shared/SheetComplete.jsx'

const PANE_IDS = ['todo', 'due', 'sched']

export default function DirSoft({ home }) {
  const { state, gate, wide, pane, setPane, onOpenPage, timer, study, showToast, refreshTodo } = home
  // 表示用の値は home が変わったときだけ作り直す（home は HomeIos が useMemo でまとめている）
  const model = useMemo(() => homeModel(home), [home])
  const { dateTitle, hm, nowMin, allUnlocked, statusText, segs, left: leftCount, unlockNote } = model
  const [moreOpen, setMoreOpen] = useState(false)
  const origins = { pick: useRef(null), roll: useRef(null), more: useRef(null) }
  const tab = PANE_IDS.includes(pane) ? pane : 'todo'
  // 解除の条件（どれがまだか・時間つき）。見出しの右に短い列、カプセルを広げると一覧
  const cond = useMemo(() => condModel({ gate, todayMin: study.todayMin, target: study.target, nowMin }),
    [gate, study.todayMin, study.target, nowMin])
  const liveTask = timer.liveTask || 'タスク未選択'

  // ---- 状態のカプセル ----
  const remain = !gate ? '読み込み中' : gate.tasks_done ? 'ノルマ完了' : null
  const lockIc = allUnlocked ? <IconLockOpen className="hds-ic-lock ok" /> : <IconLock className="hds-ic-lock" />
  const compact = (
    <span className="hds-ic">
      {lockIc}
      <span className={'hds-ic-status' + (allUnlocked ? ' ok' : '')}>{statusText || '…'}</span>
      <span className="hds-ic-remain">{remain || <><span className="hds-ic-pre">解除まで</span>あと <RollingNumber value={leftCount} className="hds-ic-num" /> 件</>}</span>
      {timer.live && (
        <>
          <span className="hds-ic-sep" aria-hidden="true" />
          <span className="hd-pulse" aria-hidden="true" />
          <span className={'hds-ic-live' + (timer.counts && !timer.counts.counting ? ' pv-warn' : '')}>{timer.counts && !timer.counts.counting ? '数えていません' : '計測中'}<span className="hds-ic-livetask">{liveTask}</span></span>
        </>
      )}
    </span>
  )
  const expanded = (
    <div className="hds-ix">
      <div className="hds-ix-top">
        {lockIc}
        <span className={'hds-ic-status' + (allUnlocked ? ' ok' : '')}>{statusText}</span>
        <button type="button" className="hds-ix-link hd-press" data-ux="home.open-lock" onClick={() => onOpenPage('lock')}>制限の画面<IconChevronRight /></button>
      </div>
      <p className="hds-ix-big">{remain || <>解除まであと<RollingNumber value={leftCount} className="hds-ix-num" />件</>}</p>
      <span className="hm-segbar hds-ix-seg" aria-hidden="true">
        {(segs.length ? segs : [{ key: 'all', done: !!gate?.tasks_done }]).map((s) => (
          <span key={s.key} className={'hm-seg' + (s.done ? ' done' : '')} />
        ))}
      </span>
      {unlockNote && <p className="hds-ix-note">{unlockNote}</p>}
      <CondList m={cond} todayMin={study.todayMin} target={study.target} nowMin={nowMin} targetLocked={state.target_locked} />
      {!state.target_locked && (
        <p className="hds-ix-note">勉強の目標はまだ仮です<button type="button" className="hds-ix-inline" onClick={() => setMoreOpen(true)}>目標を決める</button></p>
      )}
      {timer.live && (
        <div className="hds-ix-live">
          <span className="hd-pulse" aria-hidden="true" />
          <span className="hds-ix-task">計測中：{liveTask}{timer.counts && !timer.counts.auto ? `（数えた ${timer.counts.credited}分）` : ''}</span>
          {/* iPhone のタイマーはアプリからは止められない（本体の /api/widget/stop は小窓だけ）。止め方を書く */}
          {timer.fromPhone ? <span className="hds-ix-note">iPhone で止めると記録されます</span>
            : <button type="button" className="hds-ix-btn hd-press" data-ux="home.timer-stop" onClick={timer.stop}><IconStop />終了して記録</button>}
        </div>
      )}
      {!timer.live && timer.stopped?.awaiting && (
        <div className="hds-ix-live">
          <span className="hds-ix-task">止めました：小窓で記録を選んでください</span>
        </div>
      )}
      {!timer.alive && (
        <div className="hds-ix-live">
          <span className="hds-ix-task">小窓が閉じています</span>
          <button type="button" className="hds-ix-btn hd-press" data-ux="home.widget-show" onClick={timer.show}><IconWindow />小窓を表示</button>
        </div>
      )}
    </div>
  )
  const island = <Island className="hds-island" compact={compact} expanded={expanded} label={`${statusText} 解除まであと${leftCount}件`} />

  // ---- 左：いま・次の1つ・今日の勉強 ----
  const left = (
    <div className="h2-left">
      <NowCard home={home} model={model} />
      <NextOne home={home} origins={origins} />
      <StudyCard home={home} />
    </div>
  )

  const head = (
    <header className="hds-head">
      <h1 className="hd-date">{dateTitle}<span className="hd-clock">{hm}</span></h1>
      {island}
      <CondStrip m={cond} todayMin={study.todayMin} target={study.target} />
      <button ref={origins.more} type="button" className="hds-pill ghost hd-press hds-more" data-ux="home.more" onClick={() => setMoreOpen(true)} aria-haspopup="dialog">
        ほかの情報<IconChevronRight />
      </button>
    </header>
  )
  // ---- 右：やること｜締め切り｜予定 ----
  const due = deadlineRows(home.sheet?.view)
  const schedLeft = model.sched.filter((x) => !(x.start && x.end && isPastAt(model.hm, x)) && !x.ev?.done).length
  const tabs = [
    { id: 'todo', label: 'やること', count: todoOpenCount(home, model) },
    { id: 'due', label: '締め切り', count: due.open, hot: due.hot },
    { id: 'sched', label: '予定', count: schedLeft },
  ]
  const pageOf = (id, body) => {
    const i = PANE_IDS.indexOf(id)
    const on = id === tab
    return (
      <section key={id} id={`h2-page-${id}`} role="tabpanel" aria-labelledby={`h2-tab-${id}`}
               className={'h2-page' + (on ? ' on' : '') + (i < PANE_IDS.indexOf(tab) ? ' from-left' : '')}
               inert={!on} aria-hidden={!on || undefined}>{body}</section>
    )
  }
  const lists = (
    <section className="h2-panel" aria-label="やること・締め切り・予定">
      <AutoTimerPending showToast={showToast} onAnswered={refreshTodo} className="hds-auto" />
      <SheetAsks view={home.sheet.view} setView={home.sheet.setView} showToast={showToast}
                 onOpenComplete={home.sheet.openComplete} className="hds-auto" />
      <HomeTabs items={tabs} value={tab} onChange={setPane} label="やること・締め切り・予定の切り替え" />
      <div className="h2-pages">
        {pageOf('todo', <SoftTodo home={home} model={model} />)}
        {pageOf('due', <DeadlinePane home={home} />)}
        {pageOf('sched', <SoftSched home={home} model={model} />)}
      </div>
    </section>
  )
  const sheets = (
    <>
      <DirSheets home={home} origins={origins} moreOpen={moreOpen} setMoreOpen={setMoreOpen} />
      <SheetComplete target={home.sheet.completing} onClose={home.sheet.closeComplete} onSubmit={home.sheet.complete} />
    </>
  )

  return (
    <div className={'home hm hd hd-soft ' + (wide ? 'is-wide fit-page' : 'is-narrow') + ' read-b'}>
      {head}
      <div className="h2-grid">
        {left}
        {lists}
      </div>
      {sheets}
    </div>
  )
}
