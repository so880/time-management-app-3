// 小窓（quick_widget）の計測状態を、アプリ全体で 1 つだけの読み込みで共有する
// - 画面が見えている間は 1 秒ごとに GET /api/widget/status。隠れている間は止め、見えた・フォーカスしたらすぐ読む
// - 小窓に開始・停止を頼んだあと（api.js が 'fc-widget-changed' を出す）もすぐ読む
// - 計測中 → 停止 に変わったとき、または記録の番号（rev：小窓・スマホから止めて記録した）が変わったとき
//   'fc-widget-stopped' を出す（習慣が自動完了しているかもしれないので、App.jsx が状態・いまの習慣を、
//   ホームが制限の状態を読み直す）。どちらで出すかは widgetEvent（純粋な関数）
// - アプリ・スマホから「止めて」と頼んだ直後は、本体が running=false（stopping=true）を返すので、
//   小窓が指示を受け取る前でも経過時間の表示はすぐ止まる
// - 経過時間は started_at（UNIX 秒・小窓と同じ時計）から floor(いま − started_at)。表示の更新は
//   started_at から数えた「ちょうど 1 秒の境目」に合わせる（小窓の 1 秒ごとの表示と同じ秒になる）
//   started_at が無いとき（スマホのタイマーで Apps Script が返さないときなど）は elapsed_sec＋読んでからの経過で数える
// - 読み込みが続けて失敗した・返事が来ないまま時間がたったときは、通信できていない（connectionState）。
//   スマホのホームは古い「計測中」を出し続けず「通信できていません。最後に確かめたのは ○時○分」と出す（2026-12-01）
import { useEffect, useState, useSyncExternalStore } from 'react'
import * as api from '../api.js'

const POLL_MS = 1000
let snap = null            // { alive, running, task, elapsed_sec, started_at, source, fetchedAt }
const subs = new Set()
let timer = 0
let inflight = false
let again = false          // 読んでいる途中に「すぐ読んで」と頼まれた：終わったらもう一度読む
let epoch = 0              // アプリから「止めて」と頼むたびに増える。頼む前に出した読み込みの返事は使わない
let lastStop = null        // アプリから最後に止めた計測 { task, at }（ヒーローの「止めました」の表示用）
let fails = 0              // 続けて失敗した読み込みの数（成功したら 0）
export const OFFLINE_AFTER_FAILS = 2   // これだけ続けて失敗したら「通信できていません」
export const STALE_MS = 8000           // 最後に読めてから（または画面に戻ってから）これより長く返事が無ければ同じ扱い
let listening = false

function emit() { subs.forEach((f) => f()) }
const visible = () => typeof document === 'undefined' || document.visibilityState === 'visible'

function setSnap(next) {
  const prev = snap
  snap = next
  if (widgetEvent(prev, next)) window.dispatchEvent(new Event('fc-widget-stopped'))
  emit()
}

async function fetchNow() {
  if (inflight) { again = true; return }
  inflight = true
  const mine = epoch
  try {
    const r = await api.getWidgetStatus()
    // 止めてと頼む前に出した読み込みの返事（まだ計測中）で、止まった表示を戻さない
    fails = 0
    if (mine === epoch) setSnap({ ...r, fetchedAt: Date.now() })
    else again = true
  } catch {
    // 本体に届かないときは前の値のまま。続けて失敗したら印（offline）を付ける（計測中かどうかは分からない）
    fails += 1
    if (fails >= OFFLINE_AFTER_FAILS && snap && !snap.offline) setSnap({ ...snap, offline: true })
  } finally {
    inflight = false
  }
  if (again) {
    again = false
    await fetchNow()
  }
}

// アプリから「止めて」と頼んだ（api.stopWidgetTimer が 'fc-widget-stop-requested' を出す）：
// 本体の返事を待たずに経過の表示を止め、「止めました」を出す
function onStopRequested(e) {
  epoch += 1
  lastStop = { task: e?.detail?.task || snap?.task || '', at: Date.now() }
  if (snap) setSnap(stoppedView(snap))
  else emit()
}
if (typeof window !== 'undefined') window.addEventListener('fc-widget-stop-requested', onStopRequested)

// 止めてと頼んだ直後の表示（純粋な関数）。iPhone のタイマーはアプリからは止めないのでそのまま
export function stoppedView(st) {
  if (!st || !st.running || st.source === 'phone') return st
  return { ...st, running: false, stopping: true, task: '', elapsed_sec: 0, started_at: null, source: '' }
}

// 「止めました」の表示（純粋な関数）：null か { task, awaiting }
// - 小窓で「何をやったか」を選んでいる途中（awaiting）は、アプリから止めたかどうかに関係なく出す（選ぶまで記録されない）
// - アプリから止めたあと holdMs の間（閉じるまで）。止めた場所に「開始」のボタンがすぐ出て、
//   続けて押すと新しい計測が始まってしまう（「止めたのに数え続ける」に見えた。2026-11-09）のを防ぐ
// - 新しい計測が始まっていれば出さない
export function stopNotice(last, st, nowMs, holdMs) {
  if (st?.running) return null
  if (st?.awaiting) return { task: last?.task || '', awaiting: true }
  if (!last || nowMs - last.at > holdMs) return null
  return { task: last.task, awaiting: false }
}

function schedule() {
  clearTimeout(timer)
  if (!subs.size || !visible()) return
  timer = setTimeout(async () => { await fetchNow(); schedule() }, POLL_MS)
}

export function refreshWidgetStatus() {
  return fetchNow().then(schedule)
}

function onWake() {
  if (!visible()) { clearTimeout(timer); return }
  // 隠れていた間は読んでいない：戻った時刻から数え直す（戻った直後に「通信できていません」と出さない）
  if (snap) { snap = { ...snap, waitFrom: Date.now() }; emit() }
  refreshWidgetStatus()
}

function subscribe(fn) {
  subs.add(fn)
  if (!listening) {
    listening = true
    document.addEventListener('visibilitychange', onWake)
    window.addEventListener('focus', onWake)
    window.addEventListener('fc-widget-changed', onWake)
  }
  if (subs.size === 1) refreshWidgetStatus()
  return () => {
    subs.delete(fn)
    if (!subs.size) {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', onWake)
      window.removeEventListener('focus', onWake)
      window.removeEventListener('fc-widget-changed', onWake)
      listening = false
    }
  }
}
const getSnapshot = () => snap

// 前の状態 → 新しい状態で「止まった・記録が増えた」と知らせるか（読み直しの合図）
export function widgetEvent(prev, next) {
  if (!prev || !next) return false
  if (prev.running && !next.running) return true
  return typeof prev.rev === 'number' && typeof next.rev === 'number' && prev.rev !== next.rev
}

// 本体と通信できているか（純粋な関数）：{ ok, lastOkAt }。lastOkAt＝最後に読めた時刻（ミリ秒。まだなら null）。
// 読み込みが続けて失敗した（offline）か、最後に読めた時刻（画面に戻った時刻のほうが後ならそれ）から staleMs より長いと ok=false
export function connectionState(st, nowMs, staleMs = STALE_MS) {
  if (!st) return { ok: true, lastOkAt: null }
  const lastOkAt = st.fetchedAt ?? null
  const since = Math.max(st.fetchedAt ?? 0, st.waitFrom ?? 0)
  return { ok: !st.offline && nowMs - since <= staleMs, lastOkAt }
}

// 開始の指示が小窓に届かないまま失効した（本体の start_failed）を、どれだけの間出すか
export const START_FAILED_SHOW_MS = 10 * 60 * 1000
// 「始まりませんでした」の対象（純粋な関数）：{ task } か null。計測中・古いもの・形が違うものは出さない
export function startFailedNotice(st, nowMs, showMs = START_FAILED_SHOW_MS) {
  const f = st?.start_failed
  if (!f || st.running || typeof f.at !== 'number') return null
  return nowMs - f.at * 1000 <= showMs ? { task: f.task || '' } : null
}

// 1 秒ごと（stepMs）に今の時刻を返す（通信の様子の表示用）
export function useNowMs(stepMs = 1000) {
  const [nowMs, setNowMs] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNowMs(Date.now()), stepMs)
    return () => clearInterval(t)
  }, [stepMs])
  return nowMs
}

// iPhone から始めた計測は、タスク名の先頭に 📱 が付いて届く（GAS の取り込み）
const PHONE_MARK = /^📱\s*/
export const isFromPhone = (task) => PHONE_MARK.test(task || '')
export const stripPhone = (task) => (task || '').replace(PHONE_MARK, '')

// 小窓の状態（読み込み前は null）
export function useWidgetStatus() {
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}

// 「止めました」「小窓で記録を選んでください」の表示（stopNotice）と、閉じる操作。holdMs たったら自動で消える
const getLastStop = () => lastStop
export function dismissStopNotice() {
  lastStop = null
  emit()
}
export function useStopNotice(holdMs = 60000) {
  const st = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
  const last = useSyncExternalStore(subscribe, getLastStop, getLastStop)
  const [expired, setExpired] = useState(null)   // 時間切れになった止めた記録（その記録の間は出さない）
  useEffect(() => {
    if (!last) return undefined
    const t = setTimeout(() => setExpired(last), Math.max(0, last.at + holdMs - Date.now() + 50))
    return () => clearTimeout(t)
  }, [last, holdMs])
  return stopNotice(last, st, expired === last ? Infinity : (last?.at ?? 0), holdMs)
}

// ---- 経過秒と、次の表示更新までの待ち（テストしやすいよう純粋な関数にしておく） ----
// started_at（秒・小数）があればそれを基準に、無ければ elapsed_sec＋読んでからの経過
export function elapsedSec(st, nowMs) {
  if (!st?.running) return 0
  if (typeof st.started_at === 'number' && st.started_at > 0) return Math.max(0, Math.floor(nowMs / 1000 - st.started_at))
  return Math.max(0, (st.elapsed_sec ?? 0) + Math.floor((nowMs - (st.fetchedAt ?? nowMs)) / 1000))
}
// 次に表示が変わる瞬間までのミリ秒（started_at からちょうど k×stepMs の時刻。既定は 1 秒ごと）。
// 少し（15ms）遅らせて、境目の直前で表示しないようにする
export function nextTickDelayMs(st, nowMs, stepMs = 1000) {
  const base = typeof st?.started_at === 'number' && st.started_at > 0 ? st.started_at * 1000 : (st?.fetchedAt ?? nowMs)
  const into = (nowMs - base) % stepMs
  const wait = (into >= 0 ? stepMs - into : -into) + 15
  return Math.min(stepMs + 15, Math.max(15, wait))
}

// 計測中の経過秒。stepSec 秒の境目に合わせて描き直す（既定 1 秒。分だけ要る画面は 60）。計測していなければ 0 で止まる
export function useLiveSeconds(st, stepSec = 1) {
  const [nowMs, setNowMs] = useState(() => Date.now())
  const running = !!st?.running
  // started_at があるときは基準が変わらない限り張り直さない（無いときは読むたびに基準が変わる）
  const key = typeof st?.started_at === 'number' ? `s${st.started_at}` : `f${st?.fetchedAt ?? ''}`
  useEffect(() => {
    if (!running) return undefined
    let t = 0
    const tick = () => {
      const n = Date.now()
      setNowMs(n)
      t = setTimeout(tick, nextTickDelayMs(st, n, stepSec * 1000))
    }
    t = setTimeout(tick, nextTickDelayMs(st, Date.now(), stepSec * 1000))
    return () => clearTimeout(t)
  // eslint-disable-next-line react-hooks/exhaustive-deps -- 基準（started_at・読んだ時刻）が変わったときだけ張り直す
  }, [running, key, stepSec])
  return running ? elapsedSec(st, Math.max(nowMs, st?.fetchedAt ?? 0)) : 0
}
