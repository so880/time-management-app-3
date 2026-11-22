// ホームのデータと操作。意味のまとまりごとのフックに分けている
// - useHomeTodo：今日のやること（必須・習慣・記録・週単位）と完了の操作
// - useHomeTimer：小窓のタイマー（計測中か・開始・終了・小窓の表示）。秒の表示は LiveClock.jsx が自分で描き直す
// - useHomeRoulette：ルーレット（回す・選ぶ・始める）と「自分で選んで始める」
// - useHomeStudy：勉強の目標・今日の分・今週・連続・推移（まだ勉強できる時間は RemainTime.jsx）
// - useHomeEventForm：ホームから今日の予定を足すフォーム
// 画面（DirSoft と部品）は、これらのまとまりをそのまま受け取る。データの取得・書き込みはここだけ。
// 返す値は useMemo でまとめ、中身が変わったときだけ新しいものになる（画面の描き直しを減らす）
import { useCallback, useMemo, useState } from 'react'
import * as api from '../../api.js'
import { ensureNotifyPermission } from '../../components/notify.js'
import { habitNeedMinutes } from '../../lib/constants.js'
import { addDays, weekdayJa, ymd } from '../../lib/format.js'
import { usePolling } from '../../lib/usePolling.js'
import { activeAssignments } from '../../lib/assignments.js'
import { runAction, useAsyncAction } from '../../lib/useAsyncAction.js'
import { dismissStopNotice, refreshWidgetStatus, stripPhone, isFromPhone, useLiveSeconds, useStopNotice, useWidgetStatus } from '../../lib/widgetStatus.js'
import { gateProgress } from './unlockConds.js'
import { isHabitFull } from '../../lib/habitLevel.js'

const LEAVE_MS = 450  // 完了にした行が縮んで消えるまで、一覧の読み直しを待つ時間

// ---- 今日のやること ----
export function useHomeTodo({ gate, refreshTodo, showToast }) {
  const [leaving, setLeaving] = useState([])
  // 完了・取り消し。完了は行が縮んで消えるのを待ってから一覧を読み直す。失敗は「⚠️ 理由」
  const check = useCallback(async (itemId, done, level = 'full') => {
    if (done) setLeaving((l) => (l.includes(itemId) ? l : [...l, itemId]))
    await runAction(showToast, async () => {
      await Promise.all([api.checkTodo(itemId, done, level),
                         done ? new Promise((res) => setTimeout(res, LEAVE_MS)) : Promise.resolve()])
      await refreshTodo()
    })
    setLeaving((l) => l.filter((x) => x !== itemId))
  }, [refreshTodo, showToast])
  return useMemo(() => {
    const gHabits = gate?.habits ?? []
    const periodic = gate?.periodic ?? []
    return {
      gate, leaving, check,
      mustOpen: gate ? gate.required.filter((x) => !x.checked || leaving.includes(x.id)) : [],
      mustDone: gate ? gate.required.filter((x) => x.checked && !leaving.includes(x.id)) : [],
      // 📝 記録だけの習慣（筋トレ等）は「記録」欄に出す（解放条件には入らない）
      recordHabits: gHabits.filter((x) => x.record_only),
      gateHabits: gHabits.filter((x) => !x.record_only),
      periodic,
      periodicDue: periodic.filter((p) => p.due && !p.checkedToday).length,
    }
  }, [gate, leaving, check])
}

// ---- 小窓のタイマー ----
// 生存確認＋計測中の状態（アプリ全体で 1 つの読み込み：lib/widgetStatus.js。見えている間 1 秒ごと）
// 経過の秒の表示は LiveClock（wst を渡す）。ここでは「今日の勉強」に足す分だけを、分の境目で数え直す
export function useHomeTimer({ showToast, refreshTodo }) {
  const wst = useWidgetStatus()
  // 止めた直後の「止めました」／小窓で何をやったか選んでいる途中（null か { task, awaiting }）
  const stopped = useStopNotice()
  const liveMin = Math.floor(useLiveSeconds(wst, 60) / 60)
  const running = !!wst?.running
  const task = running ? wst.task : ''
  // 習慣をタイマー（小窓）で始める。規定時間で自動完了になる
  const start = useCallback((x) => runAction(showToast, () => api.startWidgetTimer(x.title),
    x.start && x.end ? 'タイマー（小窓）で開始しました ⏱ 規定時間で自動完了になります'
      : `タイマー（小窓）で開始しました ⏱ ${habitNeedMinutes(x)}分で自動完了になります`), [showToast])
  // 止める：本体は指示を出した時点で「止まった」と返すので、経過の表示はすぐ止まる。
  // 記録は小窓が書き、書いたら widget/status の rev が変わって今日の勉強・習慣を読み直す（lib/widgetStatus.js）
  const stop = useCallback(() => runAction(showToast, async () => { await api.stopWidgetTimer(); await refreshTodo() },
    '小窓のタイマーを止めました（記録は小窓から届きしだい反映します）'), [showToast, refreshTodo])
  // 小窓を表示（3 秒後に生きているか確認し直す）
  const show = useCallback(() => runAction(showToast, async () => {
    await api.showWidget()
    setTimeout(refreshWidgetStatus, 3000)
  }, '', '小窓の起動に失敗しました'), [showToast])
  const alive = wst ? !!wst.alive : true
  return useMemo(() => ({
    wst, alive, live: running, liveMin,
    liveTask: stripPhone(task), fromPhone: isFromPhone(task),
    auto: running && !!wst?.auto,   // 自動のタイマーが計測中（止めたあと何をしていたか答える）
    start, stop, show, stopped: stripPhoneNotice(stopped), dismissStopped: dismissStopNotice,
  }), [wst, alive, running, liveMin, task, start, stop, show, stopped])
}

function stripPhoneNotice(n) {
  return n ? { ...n, task: stripPhone(n.task) } : null
}

// ---- ルーレットと「自分で選んで始める」 ----
// お題は { cat: '勉強' | '気分転換', task: 名前 } で持つ（表示の文字列から読み取らない）
export function useHomeRoulette({ state, onStateChange, showToast }) {
  // 実行中は押しても 2 回目は動かない。失敗は「⚠️ 理由」（useAsyncAction）
  const [run, busy] = useAsyncAction(showToast)
  const [selected, setSelected] = useState(null)
  const [pickOpen, setPickOpen] = useState(false)
  const [pickLists, setPickLists] = useState(null)
  const [pickFree, setPickFree] = useState('')

  const roll = useCallback(() => run(async () => {
    await api.rollRoulette()
    const st = await api.getState()
    setSelected(st.rolled_options ? { cat: '勉強', task: st.rolled_options['勉強'] } : null)
    onStateChange(st)
  }), [run, onStateChange])
  const start = useCallback(() => {
    if (!selected) return
    ensureNotifyPermission()
    run(async () => onStateChange(await api.chooseTask(selected.cat, selected.task)))
  }, [run, selected, onStateChange])
  const openPick = useCallback(async () => {
    setPickOpen(true)
    setPickLists(null)
    const r = await runAction(showToast, () => Promise.all([api.getTodoToday(), api.getAssignments()]), '', '候補を読み込めませんでした')
    if (!r.ok) { setPickLists({ must: [], habits: [], roulette: [] }); return }
    const [td, asg] = r.value
    setPickLists({
      must: td.must.filter((x) => !x.checked).map((x) => x.title),
      habits: td.habits.filter((x) => !isHabitFull(x)).map((x) => x.title),   // 着手のものも続きを選べる
      roulette: activeAssignments(asg).map((a) => a.title),
    })
  }, [showToast])
  const startPicked = useCallback((title) => {
    const t = (title || '').trim()
    if (!t) return
    ensureNotifyPermission()
    run(async () => {
      const st = await api.chooseTask('勉強', t)
      setPickOpen(false)
      onStateChange(st)
    })
  }, [run, onStateChange])
  const closePick = useCallback(() => setPickOpen(false), [])

  const ro = state.rolled_options
  const studyOnly = !!(state.last_was_refresh || state.force_study_only)
  const choices = useMemo(() => (ro
    ? [{ cat: '勉強', task: ro['勉強'] }, ...(!studyOnly ? [{ cat: '気分転換', task: ro['気分転換'] }] : [])]
    : []), [ro, studyOnly])
  const pick = useMemo(() => ({
    open: pickOpen, close: closePick, lists: pickLists, free: pickFree, setFree: setPickFree, openPick, startPicked,
  }), [pickOpen, closePick, pickLists, pickFree, openPick, startPicked])
  return useMemo(() => ({ busy, ro, roll, start, selected, setSelected, choices, pick }),
    [busy, ro, roll, start, selected, choices, pick])
}

// 目標（分）→ ステッパーの時間・分（時間は 16 まで、分は 15 分刻み）
const targetH = (v) => Math.min(Math.floor(v / 60), 16)
const targetM = (v) => Math.min(Math.round((v % 60) / 15) * 15, 45)

// ---- 勉強の目標・今日・今週・推移 ----
export function useHomeStudy({ state, logs, settings, onStateChange, showToast, gate, brief, liveMin, resetTick, today }) {
  const [h, setH] = useState(() => targetH(state.target_value))
  const [m, setM] = useState(() => targetM(state.target_value))
  // 本体の目標が変わったら（別のタブ・小窓・日付の切り替え）ステッパーも合わせる（前回の値から state を合わせる書き方）
  const [prevTarget, setPrevTarget] = useState(state.target_value)
  if (prevTarget !== state.target_value) {
    setPrevTarget(state.target_value)
    setH(targetH(state.target_value))
    setM(targetM(state.target_value))
  }
  const [recent, setRecent] = useState([])
  const [dayRates, setDayRates] = useState([])
  const [presence, setPresence] = useState(null)  // 今日の在席まとめ
  // 最近14日の推移（5分ごと。勉強時間が増えたら読み直す）。裏の読み込みなので失敗は知らせない
  usePolling((isAlive) => {
    api.getRecentStats(14).then((r) => { if (isAlive()) setRecent(r) }).catch(() => {})
  }, 300000, [resetTick, state.study_time_total])
  // 習慣の達成率・今日の在席（2分ごと。やることが変わったら読み直す）
  usePolling((isAlive) => {
    api.getHabitDailyRates(7).then((r) => { if (isAlive()) setDayRates(r) }).catch(() => {})
    api.getPresenceDay().then((p) => { if (isAlive()) setPresence(p) }).catch(() => {})
  }, 120000, [resetTick], { refreshOn: ['fc-todo-changed'] })

  const target = state.target_locked ? state.target_value : Math.max(30, h * 60 + m)
  const todayMin = state.study_time_total + liveMin
  const lockTarget = useCallback(() => runAction(showToast, async () => {
    onStateChange(await api.patchState({ target_value: Math.max(30, h * 60 + m), target_locked: true }))
  }), [showToast, onStateChange, h, m])

  // 今週（直近7日）の勉強と連続日数
  const week = useMemo(() => {
    const studyPerDay = {}
    for (const log of logs ?? []) {
      const ds = String(log['日付'] ?? '').slice(0, 10)
      if (!ds || !String(log['カテゴリ'] ?? '').includes('勉強')) continue
      studyPerDay[ds] = (studyPerDay[ds] ?? 0) + (parseInt(log['経過時間(分)'], 10) || 0)
    }
    const minutesOf = (key) => (key === today ? state.study_time_total : (studyPerDay[key] ?? 0))
    const base = new Date(today + 'T00:00:00')
    const weekDays = []
    for (let i = 6; i >= 0; i--) {
      const d = addDays(base, -i)
      const key = ymd(d)
      weekDays.push({ key, label: weekdayJa(d), min: minutesOf(key), isToday: i === 0 })
    }
    let streak = 0
    let d = base
    if (minutesOf(ymd(d)) <= 0) d = addDays(d, -1)
    while (minutesOf(ymd(d)) > 0) { streak++; d = addDays(d, -1) }
    return {
      weekDays, streak,
      weekMax: Math.max(...weekDays.map((x) => x.min), 1), weekTotal: weekDays.reduce((a, x) => a + x.min, 0),
    }
  }, [logs, today, state.study_time_total])

  // 消化率（ほかの情報の「消化率」）。必須・習慣の数は gateProgress（解除の条件と同じ数え方）
  const bars = useMemo(() => {
    const p = gateProgress(gate)
    const out = []
    if (p && p.must.total > 0) out.push({ label: '必須', done: p.must.done, total: p.must.total })
    if (p && p.habits.total > 0) out.push({ label: '習慣', done: p.habits.done, total: p.habits.total })
    if (brief && brief.events.length > 0) out.push({ label: '予定', done: brief.events.filter((e) => e.done).length, total: brief.events.length })
    if (brief && brief.study.target_min > 0) out.push({ label: '勉強', pct: Math.min(100, Math.round(brief.study.today_min / brief.study.target_min * 100)) })
    return out
  }, [gate, brief])

  const targetLocked = !!state.target_locked
  const goals = settings.goals
  const refreshMin = state.refresh_time_total
  return useMemo(() => ({
    h, m, setH, setM, target, targetLocked, todayMin, lockTarget,
    ...week, bars, recent, dayRates, presence, goals: goals ?? [], refreshMin,
  }), [h, m, target, targetLocked, todayMin, lockTarget, week, bars, recent, dayRates, presence, goals, refreshMin])
}

// ---- 今日の予定を足す ----
export function useHomeEventForm({ showToast, setBrief, today }) {
  const [evForm, setEvForm] = useState({ title: '', start: '18:00', end: '19:00' })
  const addEv = useCallback(async () => {
    if (!evForm.title.trim()) return
    const r = await runAction(showToast, async () => {
      await api.addLifeEvent({ date: today, start: evForm.start, end: evForm.end,
                               title: evForm.title.trim(), category: '予定', note: '' })
      setBrief(await api.getBriefing())
    })
    if (r.ok) setEvForm((f) => ({ ...f, title: '' }))
  }, [evForm, showToast, setBrief, today])
  return useMemo(() => ({ evForm, setEvForm, addEv }), [evForm, addEv])
}
