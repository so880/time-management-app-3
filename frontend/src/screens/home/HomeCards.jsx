// ホーム（案A）の左の面：いま（計測の小さな面・砂時計つき）と、今日の勉強（満ちる棒）
// 依頼者の苦情「ホームの左の3分の2以上が計測に使われているのが無駄」（2026-12-07 決定 5）から、計測は小さな面にした。
// 中身（計測中・本体が止めた・止めた直後・次の習慣）は前のヒーロー（いま）と同じ
import { habitNeedMinutes } from '../../lib/constants.js'
import { fmtMinJa } from '../../lib/format.js'
import { habitStartedText, isHabitStarted } from '../../lib/habitLevel.js'
import LiveClock from './LiveClock.jsx'
import Hourglass from './Hourglass.jsx'
import CountedLive from '../../components/CountedLive.jsx'
import { IconPlay, IconStop, IconWindow } from './icons.jsx'

export function NowCard({ home, model }) {
  const { timer, todo, day } = home
  const { habitNext, nextItem, minsTo } = model
  const liveTask = timer.liveTask || 'タスク未選択'
  const side = (btn, label) => <div className="h2-side">{btn}<span>{label}</span></div>
  if (timer.live) {
    return (
      <section className="h2-now" aria-label="いま" aria-live="polite">
        <Hourglass running />
        <div className="h2-now-body">
          <p className="h2-kicker"><span className="hd-pulse" aria-hidden="true" />
            {timer.fromPhone ? 'iPhone で計測中' : timer.auto ? '自動で計測中・止めたあと何をしていたか答えます' : '小窓で計測中・規定時間で自動完了'}</p>
          {!timer.auto && <h2 className="h2-task">{liveTask}</h2>}
          <LiveClock wst={timer.wst} className="h2-clock h2-num" />
          {/* 計測 ○分／数えた ○分・数えていないときは理由（本体の数える分。2026-12-01） */}
          <CountedLive counts={timer.counts} className="h2-sub" />
          {timer.fromPhone && <p className="h2-sub">iPhone で止めると記録されます（表示は約30秒遅れることがあります）</p>}
        </div>
        {!timer.fromPhone && side(
          <button type="button" className="h2-round hd-press" data-ux="home.timer-stop" onClick={timer.stop} aria-label="終了して記録"><IconStop /></button>,
          '終了して記録')}
      </section>
    )
  }
  if (timer.lastStop) {
    // 本体が手のタイマーを止めた（席を離れた等。2026-12-01）：止めた時刻・計測と数えた分・続きから始める
    const ls = timer.lastStop
    return (
      <section className="h2-now" aria-label="いま" aria-live="polite">
        <Hourglass />
        <div className="h2-now-body">
          {/* 1720×640 で左の列が収まるよう、項目の名前は下の行だけに出す（知らせの文は消さない。全文は title） */}
          <p className="h2-kicker pv-warn" title={ls.view.title}>{ls.reason}ので {ls.at_hm} で止めました</p>
          <h2 className="h2-task">{ls.task}</h2>
          <p className="h2-sub">{ls.view.counted ? `${ls.view.counted}・` : ''}席に戻ったら続きから始められます</p>
          <button type="button" className="h2-ghost hd-press u-mt4" data-ux="home.laststop-close" onClick={timer.dismissLastStop}>閉じる</button>
        </div>
        {side(
          <button type="button" className="h2-round play hd-press" data-ux="home.timer-resume" aria-label={ls.view.resumeLabel}
                  onClick={() => (ls.source === 'app' ? home.roulette.resumeFocus(ls.category, ls.task) : timer.resume(ls.task))}><IconPlay /></button>,
          ls.view.resumeLabel)}
      </section>
    )
  }
  if (timer.stopped) {
    // 止めた直後：止めた場所に「開始」をすぐ出さない（続けて押すと新しい計測が始まり、止まっていないように見えた）。
    // 「次へ」は ▶ の丸にせず、前の版と同じ文字のボタン（止めた場所に開始の形を出さない）
    return (
      <section className="h2-now" aria-label="いま" aria-live="polite">
        <Hourglass />
        <div className="h2-now-body">
          <p className="h2-kicker">{timer.stopped.awaiting ? '小窓で記録を選んでください' : '止めました'}</p>
          <h2 className="h2-task">{timer.stopped.task || '計測'}</h2>
          <p className="h2-sub">{timer.stopped.awaiting ? '小窓に「何をやった？」が出ています。選ぶまで記録されません' : '記録は小窓から届きしだい反映します'}</p>
          {!timer.stopped.awaiting && (
            <button type="button" className="h2-ghost hd-press u-mt4" data-ux="home.stopped-next" onClick={timer.dismissStopped}>次へ</button>
          )}
        </div>
      </section>
    )
  }
  const nextUp = habitNext || null
  const { mustOpen } = todo
  const now = day.nowItems.length > 0 ? `いま ${day.nowItems.map((b) => b.title).join('・')}` : ''
  const next = nextItem ? `次は ${nextItem.start} ${nextItem.title}（あと${fmtMinJa(minsTo(nextItem.start))}）` : 'この後の予定はありません'
  return (
    <section className="h2-now" aria-label="いま">
      <Hourglass />
      <div className="h2-now-body">
        <p className="h2-kicker">{nextUp ? '次の習慣' : mustOpen.length ? '必須が残っています' : '計測していません'}</p>
        <h2 className="h2-task">{nextUp ? nextUp.title : mustOpen.length ? mustOpen[0].title : '下の「次の1つ」で決める'}</h2>
        <p className="h2-sub">
          {nextUp ? (isHabitStarted(nextUp) ? habitStartedText(nextUp)
            : nextUp.start && nextUp.end ? `${nextUp.start}–${nextUp.end}・タイマーで自動完了` : `自由枠・${habitNeedMinutes(nextUp)}分でタイマーが自動完了`)
            : [now, next].filter(Boolean).join('・')}
        </p>
        {nextUp && <p className="h2-sub">{[now, next].filter(Boolean).join('・')}</p>}
      </div>
      {nextUp ? side(
        <button type="button" className="h2-round play hd-press" data-ux="home.timer-start" onClick={() => timer.start(nextUp)} aria-label={`${nextUp.title} を開始`}><IconPlay /></button>,
        '開始')
        : !timer.alive && side(
          <button type="button" className="h2-round hd-press" data-ux="home.widget-show" onClick={timer.show} aria-label="小窓を表示"><IconWindow /></button>,
          '小窓を表示')}
    </section>
  )
}

// 今日の勉強：数える分（席にいた時間）／目標。解除の条件の画面・ゲームの条件と同じ数（表示だけ）
export function StudyCard({ home }) {
  const { study } = home
  const min = study.todayMin
  const target = study.target
  const ratio = target > 0 ? Math.min(1, min / target) : 0
  const left = Math.max(0, target - min)
  return (
    <section className="h2-card h2-study" aria-label="今日の勉強">
      <div className="h2-study-lab">
        今日の勉強 <b className="h2-num">{min}</b><span className="h2-dim">/ {target}分{study.targetLocked ? '' : '（仮）'}</span>
        <span className="h2-dim">{left > 0 ? `あと ${fmtMinJa(left)} でゲームの条件の勉強がそろいます` : 'ゲームの条件の勉強はそろいました'}</span>
      </div>
      <div className="h2-bar" role="progressbar" aria-valuemin={0} aria-valuemax={target} aria-valuenow={min} aria-label="今日の勉強" data-ux-auto="">
        <i style={{ width: `${Math.round(ratio * 100)}%` }} />
      </div>
    </section>
  )
}
