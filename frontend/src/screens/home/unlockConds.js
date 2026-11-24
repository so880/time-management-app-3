// 解除の条件のデータ。gate＝/api/gate/status（または /api/todo/today）をそのまま読むだけ
// 「解除まであと何件か」はホーム・その他・今日のまとめのどこでも gateProgress で数える。
//   残りの件数は本体の remaining（必須の未完了＋記録だけでない習慣の未完了）をそのまま使う
import { fmtMinJa, hmToMin } from '../../lib/format.js'
import { POLICY_FALLBACK, habitNeedMinutes } from '../../lib/constants.js'
import { isHabitFull, isHabitStarted } from '../../lib/habitLevel.js'

// 解除の進み具合。gate は /api/gate/status（required）でも /api/todo/today（must）でもよい
// leaving：完了にして消えていく途中の行の id（ホーム。完了として数える）
export function gateProgress(gate, leaving = []) {
  if (!gate) return null
  const must = gate.required ?? gate.must ?? []
  const habits = (gate.habits ?? []).filter((h) => !h.record_only)   // 「記録のみ」は解除の条件に入らない
  const mustDone = must.filter((r) => r.checked).length
  // done＝完了（full）だけ。着手（min）は started に分ける。gateOk＝解除の条件として満たした数（本体の done。着手を含むことがある）
  const habitDone = habits.filter(isHabitFull).length
  const habitStarted = habits.filter(isHabitStarted).length
  const habitGateOk = habits.filter((h) => h.done).length
  return {
    must: { items: must, done: mustDone, total: must.length },
    habits: { items: habits, done: habitDone, started: habitStarted, gateOk: habitGateOk, total: habits.length },
    left: (gate.remaining ?? []).length,
    tasksDone: !!gate.tasks_done,
    // 必須＋今日の習慣を 1 区切りずつ（ホームのバー）
    segs: [
      ...must.map((x) => ({ key: 'm' + x.id, done: x.checked || leaving.includes(x.id), title: x.title })),
      ...habits.map((x) => ({ key: 'h' + x.id, done: x.done, started: isHabitStarted(x), title: x.title })),
    ],
  }
}

// 習慣 1 つの時間の状態
export function habitState(h, nowMin) {
  const s = hmToMin(h.start); const e = hmToMin(h.end)
  if (s == null || e == null) return { win: `自由枠・${habitNeedMinutes(h)}分`, note: 'いつでも', tone: '' }
  const win = `${h.start}–${h.end}`
  if (nowMin < s) return { win, note: `${fmtMinJa(s - nowMin)}後から`, tone: '' }
  if (nowMin < e) return { win, note: `いま・あと${fmtMinJa(e - nowMin)}`, tone: 'now' }
  return { win, note: '時間外（過ぎています）', tone: 'late' }
}

// 勉強の条件は「勉強時間 ≥ 今日の目標」だけ（本体の goal_met）。ゲームの時間帯（07:00〜21:00）は別の条件（inWindow）。
//   game_base（＝goal_met かつ 時間帯の中）を勉強の ✓ に使うと、21:00 を過ぎたとき目標を達成していても未達成に見える
export function studyGoalMet(gate, todayMin, target) {
  if (typeof gate?.goal_met === 'boolean') return gate.goal_met
  // 本体が goal_met を返さない古い版：画面の分数で比べる（目標 0 は未設定として未達成）
  return (target ?? 0) > 0 && (todayMin ?? 0) >= target
}

export function condModel({ gate, todayMin, target, nowMin }) {
  const p = gateProgress(gate)
  if (!p) return null
  const gw = gate.game_window ?? POLICY_FALLBACK.game_window
  const gs = hmToMin(gw.start); const ge = hmToMin(gw.end)
  return {
    req: p.must.items, reqDone: p.must.done, habits: p.habits.items, hDone: p.habits.done,
    hStarted: p.habits.started, hGateOk: p.habits.gateOk, gw,
    inWindow: gs != null && ge != null && nowMin >= gs && nowMin < ge,
    studyOk: studyGoalMet(gate, todayMin, target),
    studyLeft: Math.max(0, (target ?? 0) - (todayMin ?? 0)),
    tasksDone: p.tasksDone,
    unlockWindow: gate.unlock_window, exempt: gate.exempt,
  }
}
