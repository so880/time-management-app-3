// 集中モード（views/active.py の移植）
// - タイマーは start_time(Unix秒) 基準：再読み込みしても継続
// - 気分転換：残り時間カウントダウン表示／勉強：達成まで終了ボタンが出ない
// - 終了時にアラーム（ビープ）＋ブラウザ通知、タブタイトルにも残り時間を表示
// - 没入(コンパクト)モードあり
import { useEffect, useRef } from 'react'
import * as api from '../api.js'
import { notify } from '../lib/notify.js'
import Sf6Trainer from '../components/Sf6Trainer.jsx'
import { playBeep, useNow } from '../lib/useNow.js'
import { BASE_TITLE } from '../lib/constants.js'
import { usePolicy } from '../lib/sharedPoll.js'
import { fmtMS } from '../lib/format.js'
import { useAsyncAction } from '../lib/useAsyncAction.js'
import { liveCounts, useTimerLive } from '../lib/timerLive.js'
import CountedLive from '../components/CountedLive.jsx'
import FatigueButton from '../components/FatigueButton.jsx'

const fmt = (ms) => fmtMS(ms / 1000)

function Active({ state, compactMode, setCompactMode, onStateChange, showToast }) {
  const now = useNow(200)
  const playedRef = useRef(false)
  const [run, busy] = useAsyncAction(showToast)
  const shortTaskMin = usePolicy().short_task_threshold_min

  const t = state.current_task
  const showTimer = t?.['カテゴリ'] === '気分転換'
  const isShort = t?.['カテゴリ'] === '勉強' && t?.duration <= shortTaskMin
  const startMs = (state.start_time ?? Date.now() / 1000) * 1000
  const endMs = startMs + (t?.duration ?? 0) * 60000
  const remain = Math.max(0, endMs - now)
  const overtime = Math.max(0, now - endMs)  // 規定時間後の延長分（終了を押すまで記録される）
  const finished = t ? now >= endMs : false
  // 計測 ○分／数えた ○分（本体の数える分＝席にいた時間）と、数えていないときの理由（2026-12-01）
  const live = useTimerLive(!!t)
  const liveSec = t ? Math.max(0, Math.floor((now - startMs) / 1000)) : 0
  const counts = liveCounts(live, liveSec, now)

  // タブタイトル（他の作業中でも残り時間が分かる）
  const title = !t
    ? BASE_TITLE
    : showTimer
      ? (finished ? `⏰ 終了！ | ${BASE_TITLE}` : `☕ ${fmt(remain)} | ${t['タスク']}`)
      : (finished ? `✅ +${fmt(overtime)} 延長中 | ${BASE_TITLE}` : `📚 集中モード実行中 | ${BASE_TITLE}`)
  useEffect(() => {
    document.title = title
  }, [title])
  useEffect(() => () => { document.title = BASE_TITLE }, []) // 画面を離れたら戻す

  // 終了時刻を過ぎた瞬間に1回だけ：アラーム＋（タブが裏なら）ブラウザ通知
  useEffect(() => {
    if (finished && !playedRef.current) {
      playedRef.current = true
      if (showTimer || !compactMode) playBeep()
      if (document.hidden) {
        notify('⏰ 終了時間です！', t?.['タスク'] ?? '')
      }
    }
  }, [finished, showTimer, compactMode, t])

  if (!t) {
    // タスクが無いのにこの画面に来た場合の保険
    return (
      <div>
        <p>実行中のタスクがありません。</p>
        <button type="button" onClick={() => run(async () => onStateChange(await api.patchState({ page: 'dashboard' })))}>
          ダッシュボードへ戻る
        </button>
      </div>
    )
  }

  // 終了・短縮・SOS：本体の返事を待って画面を切り替える。失敗は「⚠️ 理由」（押せないまま固まらない）
  const guard = (fn) => () => run(async () => onStateChange(await fn()))
  const doFinish = guard(() => api.finishTask())
  const doShorten = guard(() => api.shortenTask())
  const doSos = guard(() => api.sosTask())

  // ===== 没入(コンパクト)モード =====
  if (compactMode) {
    return (
      <div>
        <button type="button" className="small" onClick={() => setCompactMode(false)}
                title="終了する場合はここを押して元の画面に戻ってください">
          🗖 拡大表示に戻す
        </button>
        <div className="compact-panel">
          <div className="compact-task">{t['タスク']}</div>
          {showTimer ? (
            finished ? (
              <div className="compact-alarm">⏰ 終了！拡大して記録してください</div>
            ) : (
              <div className="compact-timer">{fmt(remain)}</div>
            )
          ) : finished ? (
            <div className="compact-alarm">✅ 達成！拡大して記録</div>
          ) : (
            <div className="compact-stoic">集中モード実行中...</div>
          )}
          <CountedLive counts={counts} />
          <FatigueButton showToast={showToast} className="u-mt8" />
        </div>
      </div>
    )
  }

  // ===== 通常表示（フルサイズ） =====
  return (
    <div>
      <button type="button" className="small" onClick={() => setCompactMode(true)} title="没入表示（背景メイン）にする">
        🗕
      </button>
      <h1 className="active-title">{t['タスク']}</h1>

      {t['タスク'].includes('スト6') && <Sf6Trainer />}

      {showTimer ? (
        finished ? (
          <div className="alarm-banner">⏰ 終了時間です！</div>
        ) : (
          <div className="timer-big">{fmt(remain)}</div>
        )
      ) : finished ? (
        <div className="timer-done">
          {'✅ 規定時間クリア！ここからは延長戦。\n終了を押すまでの時間もすべて記録されます。'}
          <div className="timer-big u-mt8">＋{fmt(overtime)}</div>
        </div>
      ) : (
        <div className="timer-stoic">
          {'予定時間: ？？？ 分\n（見事達成するまで終了ボタンは出現しません）'}
        </div>
      )}

      <CountedLive counts={counts} className="u-mt8" />
      {/* 疲れた：どこで疲れたかの記録だけ（タイマーは止めない。2026-12-03 決定 5） */}
      <FatigueButton showToast={showToast} className="u-mt8" />

      <div className="hr" />

      {isShort && (
        <div className="info-box">
          🟡 これは短い課題です。途中でも『🔁 終了してもう1回抽選』を押せます
          （規定の時間ぶん、もう一度だけ抽選します）。
        </div>
      )}

      <div className="two-btn">
        {/* 勉強は達成まで終了ボタンを出さない（気分転換は常に出す） */}
        {(showTimer || finished) ? (
          <button type="button" className="primary" onClick={doFinish} disabled={busy}>
            ■ 終了して記録する
          </button>
        ) : (
          <div />
        )}
        {isShort ? (
          <button type="button" onClick={doShorten} disabled={busy}>🔁 終了してもう1回抽選する</button>
        ) : t['カテゴリ'] === '勉強' ? (
          <button type="button" onClick={doSos} disabled={busy}>🚨 集中切れ！(SOS)</button>
        ) : (
          <div />
        )}
      </div>

      {/* 短い課題でもSOSは使えるように別行で用意（既存と同じ） */}
      {isShort && (
        <div className="u-mt12">
          <button type="button" className="u-w100" onClick={doSos} disabled={busy}>
            🚨 集中切れ！(SOS)
          </button>
        </div>
      )}
    </div>
  )
}

export default Active
