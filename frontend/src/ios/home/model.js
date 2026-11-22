// ホームの表示用の値：HomeIos.jsx の home（todo・timer・day など）を、画面に出す形に並べ直す（homeModel）。
// 読み込みはしない。書き込みは予定の完了（toggleEvent）と、完了の確認（confirmComplete・confirmCheck）だけ。ほかの操作は useHome.js
import * as api from '../../api.js'
import { hmOf, hmToMin, weekdayJa } from '../../lib/format.js'
import { gameWindowText } from '../../lib/constants.js'
import { inRangeAt } from '../../lib/schedule.js'
import { confirmDialog } from '../../lib/confirm.js'
import { runAction } from '../../lib/useAsyncAction.js'
import { gateProgress } from './unlockConds.js'
import { isHabitFull, isHabitStarted } from '../../lib/habitLevel.js'

// 完了にするときは確認してから（依頼者の指示）。取り消しは確認なし。答えは Promise<boolean>
export const confirmComplete = (title) => confirmDialog(`「${title}」を完了にしますか？`, { ok: '完了にする' })
// チェックボックスの onChange：入れるときだけ確認する（制御コンポーネントなので、確認の間・やめたときは元の状態のまま）
export const confirmCheck = (title, fn) => async (e) => {
  const on = e.target.checked
  if (on && !(await confirmComplete(title))) return
  fn(on)
}

export function homeModel(home) {
  const { gate, now, showToast, refreshTodo, todo, day } = home
  const { gateHabits, recordHabits, mustDone, leaving } = todo
  const d = new Date(now)
  const hm = hmOf(d)
  const nowMin = d.getHours() * 60 + d.getMinutes()
  const dateTitle = `${d.getMonth() + 1}月${d.getDate()}日 ${weekdayJa(d)}曜日`

  // 状態の印（制限中＝オレンジ／解除中＝緑）
  const allUnlocked = !!gate && gate.site_unlocked && gate.game_unlocked
  const statusText = !gate ? '' : allUnlocked ? '解除中' : gate.site_unlocked ? 'ゲームは制限中' : '制限中'

  // 解除まで：必須＋今日の習慣（記録のみは入らない）を 1 区切りずつ。残りの件数は本体の remaining
  const progress = gateProgress(gate, leaving)
  const segs = progress?.segs ?? []
  const left = progress?.left ?? 0
  const unlockNote = !gate ? ''
    : gate.unlockedBy === 'emergency' ? '承認された解除の時間帯です'
    : gate.unlockedBy === 'exempt' ? '面接などの特例で制限を外しています'
    : gate.unlocked && gate.game_unlocked ? 'サイトとゲームの制限は解除されています'
    : gate.unlocked ? `サイトは解除中。ゲームは勉強目標と ${gameWindowText(gate)} が条件です`
    : '必須と習慣が全部終わるとサイトの制限が外れます'

  // 今日の予定（授業・予定・Google。生活の時間割と習慣は除く…は次の予定の計算だけ）
  const habitTitles = new Set((gate?.habits ?? []).map((x) => x.title))
  const timetable = (day.brief?.timetable ?? []).filter((b) => !habitTitles.has(b.title))
  const sched = [
    ...timetable.map((b, i) => ({ key: 't' + i, kind: b.category === '大学' ? 'class' : 'life', start: b.start, end: b.end, title: b.title, room: b.room })),
    ...day.events.map((e) => ({ key: 'e' + (e.id ?? e.start + e.title), kind: 'event', start: e.start, end: e.end, title: e.title, ev: e })),
    ...day.google.filter((g) => g.allday || !timetable.some((b) => b.title && g.title && (g.title.includes(b.title) || b.title.includes(g.title))))
      .map((g, i) => ({ key: 'g' + (g.id || i), kind: 'google', start: g.allday ? '' : g.start, end: g.allday ? '' : g.end, title: g.title, allday: g.allday, location: g.location })),
  ].sort((a, b) => (a.start || '').localeCompare(b.start || ''))
  const nextItem = sched.filter((b) => b.kind !== 'life' && b.start && b.start > hm)[0]
  const minsTo = (t) => (hmToMin(t) ?? nowMin) - nowMin
  const kindLabel = (k) => (k === 'class' ? '授業' : k === 'google' ? 'Google' : k === 'event' ? '予定' : '')
  const toggleEvent = (ev) => (on) => runAction(showToast, async () => { await api.setLifeEventDone(ev.id, on); await refreshTodo() })

  // やること
  // 完了＝full だけ。着手（min）はまだの側に残す（完了には続けた計測が要る。表示は SoftLists）
  const doneHabits = gateHabits.filter((x) => isHabitFull(x) && !leaving.includes(x.id))
  const openHabits = gateHabits.filter((x) => !isHabitFull(x) || leaving.includes(x.id))
  const doneRecords = recordHabits.filter((x) => x.checked && !leaving.includes(x.id))
  const openRecords = recordHabits.filter((x) => !x.checked || leaving.includes(x.id))
  const doneCount = mustDone.length + doneHabits.length + doneRecords.length
  // 次にやる習慣：いまの時間帯のもの → これから始まるもの → 自由枠 の順（着手済みは、まだのものの後）
  const habitNext = [...openHabits].filter((x) => !leaving.includes(x.id)).sort((a, b) => {
    const rank = (x) => (!x.start || !x.end ? 2 : inRangeAt(hm, x) ? 0 : x.start > hm ? 1 : 3)
    return Number(isHabitStarted(a)) - Number(isHabitStarted(b)) || rank(a) - rank(b) || (a.start || '99').localeCompare(b.start || '99')
  })[0] || null

  return {
    d, hm, nowMin, dateTitle, allUnlocked, statusText, segs, left, unlockNote,
    sched, nextItem, minsTo, kindLabel, toggleEvent,
    doneHabits, openHabits, doneRecords, openRecords, doneCount, habitNext,
  }
}
