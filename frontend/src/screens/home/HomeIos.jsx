// ホーム：データの読み込みと操作をここに集め、見せ方は DirSoft.jsx に渡す
// 渡す値は意味のまとまり（todo・timer・roulette・study・day。中身は useHome.js）を 1 つの home にまとめたもの。
// 時計は分の境目でだけ進める（秒ごとに変わる表示は LiveClock・RemainTime が自分で描き直す）
import { useCallback, useEffect, useMemo, useState } from 'react'
import * as api from '../../api.js'
import DirSoft from './DirSoft.jsx'
import { useHomeEventForm, useHomeRoulette, useHomeStudy, useHomeTimer, useHomeTodo } from './useHome.js'
import { useMinuteNow } from '../../lib/useNow.js'
import { usePolling } from '../../lib/usePolling.js'
import { hmOf } from '../../lib/format.js'
import { inRangeAt } from '../../lib/schedule.js'
import { refreshGateStatus, useGateStatus, usePresenceConfig } from '../../lib/sharedPoll.js'
import { useMedia } from '../../lib/useMedia.js'
import { useToday } from '../../lib/useToday.js'
import { useSheet } from '../../lib/useSheet.js'

// 📐 横幅が広い横画面（wide）は 2 列、それ以外は縦に積む。ページ全体はスクロールしない（styles/base.css .fit-page）
const MQ_WIDE = '(min-width: 1000px) and (orientation: landscape)'

function HomeIos({ settings, state, logs, onStateChange, resetTick, onOpenPage, showToast }) {
  const now = useMinuteNow()
  const today = useToday()
  // 📐 画面比率に合わせた並びと、やること／予定の切り替え
  const wide = useMedia(MQ_WIDE)
  const [pane, setPane] = useState('due')   // 最初は「締め切り」（2026-12-07 依頼者の決定）
  // 横画面はウルトラワイドの横幅を使う：本文の最大幅 1180px → 1640px。縦置き・スマホは元のまま
  useEffect(() => {
    const root = document.documentElement
    if (wide) root.style.setProperty('--fc-max', '1640px')
    else root.style.removeProperty('--fc-max')
    return () => root.style.removeProperty('--fc-max')
  }, [wide])

  // 制限の状態・カメラの設定はアプリ全体で 1 つの読み込み（lib/sharedPoll.js）。ホームを開いたときにも読み直す
  const gate = useGateStatus({ mountRefresh: true })
  const cam = usePresenceConfig()   // 📷 在席判定の状態（オンのときだけ在席の行を出す）

  // 今日のまとめ（10分ごと。勉強時間が増えたら読み直す）。裏の読み込みなので失敗は知らせない
  const [brief, setBrief] = useState(null)
  usePolling((isAlive) => {
    api.getBriefing().then((b) => { if (isAlive()) setBrief(b) }).catch(() => {})
  }, 600000, [resetTick, state.study_time_total])
  // 完了・計測の終了・予定の完了のあと：制限の状態とまとめを読み直す（失敗は押した操作の側で知らせる）
  const refreshTodo = useCallback(async () => {
    const [, b] = await Promise.all([refreshGateStatus(), api.getBriefing()])
    setBrief(b)
  }, [])

  const todo = useHomeTodo({ gate, refreshTodo, showToast })
  const timer = useHomeTimer({ showToast, refreshTodo })
  const roulette = useHomeRoulette({ state, onStateChange, showToast })
  const study = useHomeStudy({ state, logs, settings, onStateChange, showToast, gate, brief, counts: timer.counts, resetTick, today })
  const eventForm = useHomeEventForm({ showToast, setBrief, today })
  // シートの締め切りが近いもの（「締め切り」の面・問い・完了のシート。解除の条件には入らない）
  const sheet = useSheet(showToast)

  // いまの予定（時間割・予定・Google の終日でないもの）
  const hm = hmOf(now)
  const day = useMemo(() => ({
    brief, setBrief,
    nowItems: brief ? [...(brief.timetable ?? []), ...(brief.events ?? []), ...(brief.google ?? []).filter((g) => !g.allday)]
      .filter((b) => b.start && b.end && inRangeAt(hm, b)) : [],
    events: brief?.events ?? [], google: brief?.google ?? [], dueSoon: brief?.assignments ?? [],
    ...eventForm,
  }), [brief, hm, eventForm])

  const home = useMemo(() => ({
    state, settings, now, wide, pane, setPane, showToast, onOpenPage, gate, cam, refreshTodo,
    todo, timer, roulette, study, day, sheet,
  }), [state, settings, now, wide, pane, showToast, onOpenPage, gate, cam, refreshTodo, todo, timer, roulette, study, day, sheet])

  return <DirSoft home={home} />
}

export default HomeIos
