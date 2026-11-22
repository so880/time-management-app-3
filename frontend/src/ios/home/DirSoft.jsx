// ホーム「やわらかい」。Safari のように直感的でやわらかい見た目（依頼者の希望）
// - 1 枚の大きな丸い面（ヒーロー）に「いま」とルーレットのリールを一緒に置く。リールの結果はその場で開始のカードに伸びる
// - 状態は小さなカプセル（Island）：制限・解除まであと N 件・計測中。押す／乗せると、その場からばねで広がり解除の条件の一覧が出る
//   （経過時間はヒーローの大きな時計だけ。カプセルには出さない。解除の条件は見出しの右にも短く）
// - やること／予定は、真ん中に今の名前・左右に隣がのぞく切り替え（Safari のタブグループ風）。中身は横に滑って入れ替わる
// - 下のタブバーも同じ形の浮いたバー（SoftTabBar、IosShell.jsx）
// データと操作は HomeIos.jsx の home（todo・timer・roulette・study・day のまとまり）をそのまま使う
import { useMemo, useRef, useState } from 'react'
import { habitNeedMinutes } from '../../lib/constants.js'
import { fmtMinJa } from '../../lib/format.js'
import { homeModel } from './model.js'
import DirSheets from './DirSheets.jsx'
import Island from './Island.jsx'
import RouletteStage from './RouletteStage.jsx'
import PeekSwitcher from './PeekSwitcher.jsx'
import LiveClock from './LiveClock.jsx'
import RollingNumber from './RollingNumber.jsx'
import { SoftTodo, SoftSched } from './SoftLists.jsx'
import { CondList, CondStrip } from './UnlockConds.jsx'
import { condModel } from './unlockConds.js'
import { habitStartedText, isHabitStarted } from '../../lib/habitLevel.js'
import { IconChevronRight, IconLock, IconLockOpen, IconPlay, IconStop, IconWindow } from './icons.jsx'
import AutoTimerPending from '../AutoTimerPending.jsx'

const PANES = [{ id: 'todo', label: 'やること' }, { id: 'sched', label: '予定' }]

export default function DirSoft({ home }) {
  const { state, gate, wide, pane, setPane, onOpenPage, timer, todo, study, day, showToast, refreshTodo } = home
  // 表示用の値は home が変わったときだけ作り直す（home は HomeIos が useMemo でまとめている）
  const model = useMemo(() => homeModel(home), [home])
  const { dateTitle, hm, nowMin, allUnlocked, statusText, segs, left, unlockNote, nextItem, minsTo, habitNext } = model
  const [moreOpen, setMoreOpen] = useState(false)
  const origins = { pick: useRef(null), roll: useRef(null), more: useRef(null) }
  const tab = pane === 'sched' ? 'sched' : 'todo'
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
      <span className="hds-ic-remain">{remain || <><span className="hds-ic-pre">解除まで</span>あと <RollingNumber value={left} className="hds-ic-num" /> 件</>}</span>
      {timer.live && (
        <>
          <span className="hds-ic-sep" aria-hidden="true" />
          <span className="hd-pulse" aria-hidden="true" />
          <span className="hds-ic-live">計測中<span className="hds-ic-livetask">{liveTask}</span></span>
        </>
      )}
    </span>
  )
  const expanded = (
    <div className="hds-ix">
      <div className="hds-ix-top">
        {lockIc}
        <span className={'hds-ic-status' + (allUnlocked ? ' ok' : '')}>{statusText}</span>
        <button type="button" className="hds-ix-link hd-press" onClick={() => onOpenPage('lock')}>制限の画面<IconChevronRight /></button>
      </div>
      <p className="hds-ix-big">{remain || <>解除まであと<RollingNumber value={left} className="hds-ix-num" />件</>}</p>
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
          <span className="hds-ix-task">計測中：{liveTask}</span>
          {/* iPhone のタイマーはアプリからは止められない（本体の /api/widget/stop は小窓だけ）。止め方を書く */}
          {timer.fromPhone ? <span className="hds-ix-note">iPhone で止めると記録されます</span>
            : <button type="button" className="hds-ix-btn hd-press" onClick={timer.stop}><IconStop />終了して記録</button>}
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
          <button type="button" className="hds-ix-btn hd-press" onClick={timer.show}><IconWindow />小窓を表示</button>
        </div>
      )}
    </div>
  )
  const island = <Island className="hds-island" compact={compact} expanded={expanded} label={`${statusText} 解除まであと${left}件`} />

  // ---- いま（ヒーローの左） ----
  const nextUp = habitNext || null
  const { mustOpen } = todo
  const now = timer.live ? (
    <div key="live" className="hds-now is-live" aria-live="polite">
      <p className="hds-kicker"><span className="hd-pulse" aria-hidden="true" />{timer.fromPhone ? 'iPhone で計測中' : timer.auto ? '自動で計測中・止めたあと何をしていたか答えます' : '小窓で計測中・規定時間で自動完了'}</p>
      <h2 className="hds-task">{liveTask}</h2>
      <LiveClock wst={timer.wst} className="hds-timer" />
      {timer.fromPhone ? <p className="hds-sub">iPhone で止めると記録されます（表示は約30秒遅れることがあります）</p> : (
        <div className="hds-now-acts">
          <button type="button" className="hds-round hd-press" onClick={timer.stop} aria-label="終了して記録"><IconStop /></button>
          <span className="hds-round-label">終了して記録</span>
        </div>
      )}
    </div>
  ) : timer.stopped ? (
    // 止めた直後：止めた場所に「開始」をすぐ出さない（続けて押すと新しい計測が始まり、止まっていないように見えた）
    <div key="stopped" className="hds-now" aria-live="polite">
      <p className="hds-kicker">{timer.stopped.awaiting ? '小窓で記録を選んでください' : '止めました'}</p>
      <h2 className="hds-task">{timer.stopped.task || '計測'}</h2>
      <p className="hds-sub">
        {timer.stopped.awaiting
          ? '小窓に「何をやった？」が出ています。選ぶまで記録されません'
          : '記録は小窓から届きしだい反映します'}
      </p>
      {!timer.stopped.awaiting && (
        <button type="button" className="hds-pill ghost hd-press" onClick={timer.dismissStopped}>次へ</button>
      )}
    </div>
  ) : (
    <div key="idle" className="hds-now">
      <p className="hds-kicker">
        {nextUp ? '次はこれ' : mustOpen.length ? '必須が残っています' : '計測していません'}
      </p>
      <h2 className="hds-task">{nextUp ? nextUp.title : mustOpen.length ? mustOpen[0].title : '右のリールで次の 1 つを決める'}</h2>
      {nextUp && <p className="hds-sub">{isHabitStarted(nextUp) ? habitStartedText(nextUp) : nextUp.start && nextUp.end ? `${nextUp.start}–${nextUp.end}・タイマーで自動完了` : `自由枠・${habitNeedMinutes(nextUp)}分でタイマーが自動完了`}</p>}
      {nextUp && (
        <div className="hds-now-acts">
          <button type="button" className="hds-round play hd-press" onClick={() => timer.start(nextUp)} aria-label={`${nextUp.title} を開始`}><IconPlay /></button>
          <span className="hds-round-label">開始</span>
        </div>
      )}
      {!timer.alive && (
        <button type="button" className="hds-pill ghost hd-press" onClick={timer.show}><IconWindow />小窓を表示</button>
      )}
    </div>
  )
  const nextLine = (
    <p className="hds-next">
      {day.nowItems.length > 0 && <><span className="hm-cap tint">いま</span>{day.nowItems.map((b) => b.title).join('・')}　</>}
      {nextItem ? <>次は <span className="hd-num">{nextItem.start}</span> {nextItem.title}<span className="hd-dim">・あと{fmtMinJa(minsTo(nextItem.start))}</span></> : <span className="hd-dim">この後の予定はありません</span>}
    </p>
  )
  const hero = (
    <section className="hds-hero" aria-label="いま">
      <div className="hds-hero-now">{now}{nextLine}</div>
      <div className="hds-hero-reel">
        <RouletteStage home={home} rowH={wide ? 50 : 42} origins={origins} hint={false} className="hds-stage" />
      </div>
    </section>
  )

  const head = (
    <header className="hds-head">
      <h1 className="hd-date">{dateTitle}<span className="hd-clock">{hm}</span></h1>
      {island}
      <CondStrip m={cond} todayMin={study.todayMin} target={study.target} />
      <button ref={origins.more} type="button" className="hds-pill ghost hd-press hds-more" onClick={() => setMoreOpen(true)} aria-haspopup="dialog">
        ほかの情報<IconChevronRight />
      </button>
    </header>
  )
  const lists = (
    <section className="hds-side" aria-label="やることと予定">
      <AutoTimerPending showToast={showToast} onAnswered={refreshTodo} className="hds-auto" />
      <PeekSwitcher items={PANES} value={tab} onChange={setPane} itemWidth={wide ? 150 : 124} fade={0.16} className="hds-peek" label="やること・予定の切り替え" />
      <div className="hds-pages">
        <div className="hds-pages-track" style={{ transform: `translateX(${tab === 'sched' ? -50 : 0}%)` }}>
          <div className="hds-page" inert={tab !== 'todo'} aria-hidden={tab !== 'todo' || undefined}><SoftTodo home={home} model={model} /></div>
          <div className="hds-page" inert={tab !== 'sched'} aria-hidden={tab !== 'sched' || undefined}><SoftSched home={home} model={model} /></div>
        </div>
      </div>
    </section>
  )
  const sheets = <DirSheets home={home} origins={origins} moreOpen={moreOpen} setMoreOpen={setMoreOpen} />

  return (
    <div className={'home hm hd hd-soft ' + (wide ? 'is-wide fit-page' : 'is-narrow') + ' read-b'}>
      {head}
      <div className="hds-grid">
        {hero}
        {lists}
      </div>
      {sheets}
    </div>
  )
}
