// 何か所もの画面が同じものを別々に定期読み込みしていた（制限の状態・カメラの設定・ルーレット項目）のを、
// アプリ全体で 1 つの読み込みにまとめる（lib/widgetStatus.js と同じ考え方）
// - 使っている画面が 1 つ以上ある間だけ intervalMs ごとに読む。最初に使われたときはすぐ読む
// - refresh() はいつでもすぐ読み直す（書き込みのあとなど）。返事は「最後に頼んだ分」だけを使う（古い返事で戻らない）
// - 失敗は前の値のまま（裏の読み込みなので知らせない）。refresh() の Promise は失敗を返すので、押した操作からは知らせられる
// - events：このイベントが来たら読み直す（例：'fc-todo-changed'）
import { useEffect, useSyncExternalStore } from 'react'
import * as api from '../api.js'
import { POLICY_FALLBACK } from './constants.js'

function createSharedPoll(fetcher, { intervalMs, events = [] }) {
  let snap = null
  let seq = 0
  let timer = 0
  const subs = new Set()
  const emit = () => subs.forEach((f) => f())

  function refresh() {
    seq += 1
    const mine = seq
    return fetcher().then((v) => {
      if (mine === seq) { snap = v; emit() }
      return v
    })
  }
  const quiet = () => { refresh().catch(() => {}) }

  function subscribe(fn) {
    subs.add(fn)
    if (subs.size === 1) {
      quiet()
      timer = setInterval(quiet, intervalMs)
      events.forEach((e) => window.addEventListener(e, quiet))
    }
    return () => {
      subs.delete(fn)
      if (!subs.size) {
        clearInterval(timer)
        events.forEach((e) => window.removeEventListener(e, quiet))
      }
    }
  }
  const get = () => snap
  // 値（読み込み前は null）。mountRefresh=true なら、この画面を開いたときにも読み直す
  function useValue({ mountRefresh = false } = {}) {
    const v = useSyncExternalStore(subscribe, get, get)
    useEffect(() => { if (mountRefresh) quiet() }, [mountRefresh])
    return v
  }
  return { useValue, refresh }
}

// 本体の決まりの一覧（GET /api/policy）：起動中は変わらないので、最初に使われたときに 1 回だけ読む。
// 読めない（古い本体で 404・本体が止まっている）・読み込み中は予備の値（lib/constants.js POLICY_FALLBACK）。
// 項目が欠けていても、その項目だけ予備の値で埋める
let policySnap = POLICY_FALLBACK
let policyAsked = false
const policySubs = new Set()
function subscribePolicy(fn) {
  policySubs.add(fn)
  if (!policyAsked) {
    policyAsked = true
    api.getPolicy().then((p) => {
      if (p && typeof p === 'object') {
        policySnap = { ...POLICY_FALLBACK, ...p, game_window: { ...POLICY_FALLBACK.game_window, ...(p.game_window ?? {}) } }
        policySubs.forEach((f) => f())
      }
    }).catch(() => { /* 予備の値のまま */ })
  }
  return () => { policySubs.delete(fn) }
}
const getPolicySnap = () => policySnap
export function usePolicy() {
  return useSyncExternalStore(subscribePolicy, getPolicySnap, getPolicySnap)
}

// 制限の状態（/api/gate/status）：ホーム・その他・制限の画面。やることが変わったら読み直す
const gateStatus = createSharedPoll(() => api.getGateStatus(), { intervalMs: 60000, events: ['fc-todo-changed', 'fc-widget-stopped'] })
export const useGateStatus = gateStatus.useValue
export const refreshGateStatus = gateStatus.refresh

// 在席判定（カメラ）の設定（/api/presence/config）：ホーム・その他
const presenceConfig = createSharedPoll(() => api.getPresenceConfig(), { intervalMs: 120000 })
export const usePresenceConfig = presenceConfig.useValue

// ルーレット項目（/api/assignments）：ホームのリール・その他のウィジェット
const assignments = createSharedPoll(() => api.getAssignments(), { intervalMs: 60000, events: ['fc-assignments-changed'] })
export const useAssignments = assignments.useValue
