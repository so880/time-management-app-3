// 習慣の時間帯の全画面ロック：「いまは○○の時間です」
// その習慣が未完了のあいだアプリは使えない。できることは「小窓でタイマー開始」（画角外の習慣は「終了」も）だけ。
// 完了のしかた
//   ふつうの習慣 … 小窓で計測した時間のうち、カメラで席にいた時間（今日の合計）が規定時間（時間帯の長さ）に達する
//                   （何回に分けてもよい。在席判定がオフの日は計測した時間のまま。2026-11-10 在席の確かめ）
//   画角外・カメラ停止の習慣 … 小窓で「最低時間」以上やる（タイマーだけで数える）
import { useEffect, useRef } from 'react'
import * as api from '../api.js'
import { habitNeedMinutes } from '../lib/constants.js'
import { useAsyncAction } from '../lib/useAsyncAction.js'
import { stripPhone, useLiveSeconds, useStopNotice, useWidgetStatus } from '../lib/widgetStatus.js'
import { habitLockMinutes, liveCounts, useTimerLive } from '../lib/timerLive.js'
import CountedLive from '../components/CountedLive.jsx'

function HabitLock({ info, onChanged, showToast }) {
  const h = info.habit
  const [runAction, busy] = useAsyncAction(showToast)
  // 小窓の計測状態（アプリ全体で 1 つの読み込み：lib/widgetStatus.js）。経過は started_at から（ホーム・小窓と同じ秒）
  const widget = useWidgetStatus()
  const liveSec = useLiveSeconds(widget)
  // 止めた直後（3秒）と、小窓で何をやったか選んでいる間は「開始」を押せない（止めた場所の続けての押しで始まらないように）
  const stopped = useStopNotice(3000)
  const need = info.minutes ?? habitNeedMinutes(h)
  // 定期読み込みの中から「いま表示中の習慣の分数」と「最新の onChanged」を読むための参照
  // （表示中に習慣が切り替わっても、古い分数で判定し続けないように）
  const latest = useRef({ minutes: info.minutes, onChanged })
  useEffect(() => {
    latest.current = { minutes: info.minutes, onChanged }
  }, [info.minutes, onChanged])

  // この習慣のタイマーが規定時間に達したら（サーバー側で自動完了済みのはず）すぐ再判定してロックを解く
  // 分が変わったときだけ判定する。ほかのタスクの計測は数えない
  const running = !!widget?.running && stripPhone(widget?.task) === h.title
  // 完了は今日の合計（本体の done_minutes＝記録済みの分のうち数える分：ふつうの習慣は席にいた時間）
  // ＋いまの計測の今日の分で決まる（2026-11-08 依頼者の決定。数えるかどうかは本体が判定する）。
  // バーと「今日の合計」も完了の判定と同じ数で進める：ふつうの習慣は席にいた時間（本体の /api/timer/live）、
  // timer_only の習慣（画角外・カメラ停止）はタイマーの分（2026-12-01。計測した分で進んで「終わったのに完了にならない」と見えていた）
  const before = h.done_minutes ?? 0
  const timerOnly = !!info.timer_only
  const live = useTimerLive(running)
  const nowMs = Date.now()
  const counts = liveCounts(live, liveSec, nowMs)
  const totalMin = habitLockMinutes({ before, timerOnly, counts, running, liveSec, nowMs })
  const wMin = running ? totalMin : -1
  useEffect(() => {
    const { minutes, onChanged: changed } = latest.current
    if (wMin >= 0 && wMin >= (minutes ?? need)) changed?.()
  }, [wMin, need])

  // 小窓に開始・終了を頼む。本体の返事を待ってから知らせ、ロックの状態を読み直す
  const run = (fn, msg) => runAction(async () => { await fn(); onChanged?.() }, msg)

  const elapsedMin = totalMin   // 今日の合計（完了の判定と同じ数）
  const offCamera = !!info.off_camera
  const pr = info.presence   // 在席判定がオンで、ふつうの習慣のときだけ入る（本体の services/presence.status_now）
  const counted = pr ? '（席にいた時間）' : ''
  const left = Math.max(0, need - elapsedMin)

  return (
    <div className="habit-lock">
      <div className="habit-lock-card">
        <div className="caption">{info.now}　習慣の時間です</div>
        <h1 className="habit-lock-title">いまは「{h.title}」の時間です</h1>
        <div className="habit-lock-sub">
          {h.start}〜{h.end}
          {offCamera ? `（画角外・最低 ${need}分）` : `（${need}分）`}
          {h.record_only && <span className="brief-chip u-ml8">記録のみ</span>}
        </div>

        {running ? (
          <div className="habit-lock-run">
            ⏱ 計測中・今日の合計 {elapsedMin} 分 / {need} 分{counted}
            <div className="habit-lock-bar"><div style={{ width: `${Math.min(100, elapsedMin / need * 100)}%` }} /></div>
            {!timerOnly && <CountedLive counts={counts} />}
            <div className="caption">
              {pr
                ? `今日あと${left}分（席にいた時間）。カメラで席にいた分だけを数え、${need}分に達すると自動で完了になります`
                : `今日の合計が${need}分に達すると自動で完了になります`}
              {offCamera ? `。${need}分より前に終了すると記録だけ残り、完了にはなりません` : ''}
            </div>
          </div>
        ) : (
          <div className="caption u-mt10">
            {offCamera
              ? `画角外の習慣です。小窓でタイマーを回し、${need}分以上やってから「終了」を押すと完了になります。`
              : `終わるまでアプリは使えません。小窓でタイマーを回してください（今日の合計${need}分${counted}で自動完了${before > 0 ? `・今日あと${left}分${counted}` : ''}。チェックだけでは完了になりません）。`}
          </div>
        )}

        {pr && (
          <div className={'caption u-mt10' + (pr.warn ? ' pv-warn' : '')} role="status">
            カメラ：{pr.label}
          </div>
        )}

        {!running && stopped?.awaiting && (
          <div className="caption u-mt10">止めました。小窓で「何をやった？」を選んでください（選ぶまで記録されません）</div>
        )}

        <div className="habit-lock-btns">
          {!running && (
            <button type="button" className="primary" disabled={busy || !!stopped}
                    onClick={() => run(() => api.startWidgetTimer(h.title), 'タイマー（小窓）で開始しました ⏱')}>
              ⏱ タイマーを開始（デスクトップの小窓）
            </button>
          )}
          {running && offCamera && (
            <button type="button" className={elapsedMin >= need ? 'primary' : ''} disabled={busy}
                    title={elapsedMin >= need ? '記録して完了にする' : `まだ ${need - elapsedMin} 分足りません（押すと記録はされますが完了にはなりません）`}
                    onClick={() => run(() => api.stopWidgetTimer(), '小窓のタイマーを止めて記録しました')}>
              ■ 終了して記録{elapsedMin < need ? `（あと${need - elapsedMin}分）` : ''}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

export default HabitLock
