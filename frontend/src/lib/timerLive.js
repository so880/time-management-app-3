// 計測中の「計測 ○分／数えた ○分」と、いま数えているか（本体の GET /api/timer/live：services/counting.live_view）
// 2026-12-01：205分計測して 6分しか数えられなかった日に、数えていないことと理由がどの画面にも出ていなかった。
// - 数える分（席にいた時間）は本体だけが決める。ここは本体の値と、画面の経過時間（いちばん新しい計測の分）を合わせるだけ
// - 試運転・在席判定オフの日（gating=false）は、計測した分＝数える分（今までどおり）
// - 自動のタイマー（auto）は答えるまで何にも数えないので、今日の勉強には足さない
// - 計測中だけ読む（約15秒ごと。開始・停止を頼んだとき・記録が増えたときはすぐ）。止まったら値を捨てる
import { useCallback, useSyncExternalStore } from 'react'
import * as api from '../api.js'

const POLL_MS = 15000

// ---- 計算（純粋な関数。テストしやすいよう分けておく） ----
// その日の 0時からの秒（この PC の時刻）
export function secSinceMidnight(nowMs) {
  const d = new Date(nowMs)
  return d.getHours() * 3600 + d.getMinutes() * 60 + d.getSeconds()
}

// 本体の live ＋ 画面の経過秒 → 表示に使う数
// { measured, credited, measuredToday, creditedToday, gating, counting, message, hint, detail, auto, uncounted }
// measured/credited は計測全体、*Today は今日の 0時以降（0時をまたぐ計測で、今日の勉強に前日の分を足さない）
export function liveCounts(live, liveSec, nowMs) {
  if (!live?.running) return null
  const sec = Math.max(0, liveSec || 0)
  const measured = Math.floor(sec / 60)
  const measuredToday = Math.floor(Math.min(sec, secSinceMidnight(nowMs)) / 60)
  const gating = !!live.gating
  const credited = gating ? Math.min(live.credited_min ?? 0, measured) : measured
  const creditedToday = gating ? Math.min(live.credited_today_min ?? 0, measuredToday) : measuredToday
  return {
    measured, credited, measuredToday, creditedToday, gating,
    counting: live.counting !== false,
    message: live.counting === false ? (live.message || '') : '',
    hint: live.counting === false ? (live.hint || '') : '',
    detail: live.detail || '',
    auto: !!live.auto,
    uncounted: live.uncounted ?? [],
  }
}

// 今日の勉強（数える分）＝ 記録済みの数える分 ＋ 計測中の今日の数える分（自動のタイマーは答えるまで足さない）
export function todayCountedMin(base, counts) {
  if (!counts || counts.auto) return base ?? 0
  return (base ?? 0) + counts.creditedToday
}

// 「計測 25分／数えた 18分」
export const countedLine = (c) => (c ? `計測 ${c.measured}分／数えた ${c.credited}分` : '')

// 数えなかった内訳の文（本体の uncounted：[{ code, label, minutes }]）
export const uncountedText = (items) => (items ?? []).map((x) => `${x.label} ${x.minutes}分`).join('・')

// 習慣の全画面ロックの「今日の合計」：完了の判定と同じ数（本体 quota.auto_complete_habit_by_study）
// - ふつうの習慣：記録済みの席にいた時間（done_minutes）＋ 計測中の今日の数える分
// - timer_only（画角外・カメラ停止・記録だけ）：記録済みのタイマーの分（done_minutes）＋ 計測中の今日の計測の分
// running=false（この習慣を計測していない）なら記録済みの分だけ
export function habitLockMinutes({ before, timerOnly, counts, running, liveSec, nowMs }) {
  const base = before ?? 0
  if (!running) return base
  const sec = Math.max(0, liveSec || 0)
  const measuredToday = Math.floor(Math.min(sec, secSinceMidnight(nowMs)) / 60)
  if (timerOnly) return base + measuredToday
  return base + (counts ? counts.creditedToday : 0)
}

// 集中モードを始められない理由（小窓の手のタイマーの計測中。本体の focus_api.deny_if_timer_running と同じ決まり）。
// 始められるなら空。timer はホームの useHomeTimer（live・auto・fromPhone・liveTask）
export function focusBlockedReason(timer) {
  if (!timer?.live || timer.auto || timer.fromPhone) return ''
  return `小窓で「${timer.liveTask || 'タスク未選択'}」を計測中です。小窓のタイマーを止めてから始めてください`
}

// 本体が手のタイマーを止めた知らせ（widget/status の last_stop）→ 表示の文
// { title: '席を離れたので 10:05 で止めました（「数学」）', counted: '計測 5分・数えたのは 5分' }
export function lastStopView(last) {
  if (!last) return null
  const c = last.counted
  return {
    title: `${last.reason}ので ${last.at_hm} で止めました（「${last.task}」）`,
    counted: c && c.measured_min > 0 ? `計測 ${c.measured_min}分・数えたのは ${c.credited_min}分` : '',
    resumeLabel: last.source === 'app' ? '集中モードを続きから始める' : '小窓で続きから始める',
  }
}

// ---- 読み込み（アプリ全体で 1 つ。計測中の画面が 1 つ以上ある間だけ） ----
let snap = null
let seq = 0
let timer = 0
const subs = new Set()
const emit = () => subs.forEach((f) => f())
const visible = () => typeof document === 'undefined' || document.visibilityState === 'visible'

function refresh() {
  if (!visible()) return
  seq += 1
  const mine = seq
  api.getTimerLive().then((v) => {
    if (mine === seq && subs.size) { snap = v; emit() }
  }).catch(() => { /* 前の値のまま（裏の読み込み） */ })
}

const EVENTS = ['fc-widget-changed', 'fc-widget-stopped', 'visibilitychange', 'focus']
function subscribe(fn) {
  subs.add(fn)
  if (subs.size === 1) {
    snap = null   // 前の計測の値は使わない
    refresh()
    timer = setInterval(refresh, POLL_MS)
    EVENTS.forEach((e) => (e === 'visibilitychange' ? document : window).addEventListener(e, refresh))
  }
  return () => {
    subs.delete(fn)
    if (!subs.size) {
      clearInterval(timer)
      EVENTS.forEach((e) => (e === 'visibilitychange' ? document : window).removeEventListener(e, refresh))
      snap = null
      seq += 1
    }
  }
}
const getSnap = () => snap
const noop = () => () => {}

// active（計測中）の間だけ読む。読み込み前・計測していないときは null
export function useTimerLive(active) {
  const sub = useCallback((fn) => (active ? subscribe(fn) : noop()), [active])
  const v = useSyncExternalStore(sub, getSnap, getSnap)
  return active && v?.running ? v : null
}
