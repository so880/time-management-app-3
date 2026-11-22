// 習慣の開始の通知（開始 5 分前と開始時刻。どのタブを見ていても動く。IosShell が使う）
// 1 分ごとに判定する。以前は「ちょうど 5 分前」「ちょうど開始時刻」の分だけを見ていたため、
// 判定が遅れた（スリープ・タイマーの遅れ）分を取りこぼしていた → 「その範囲に入ったら 1 回だけ」にした
//   pre：開始の 5 分前〜開始の直前 / now：時間帯の中（開いたときにすでに時間帯の中なら、そのとき 1 回）
// マナーモード（settings.habit_silent）・通知オフ（habit_notify=false）・通知に対応していない環境では何もしない
import { useEffect, useRef } from 'react'
import * as api from '../api.js'
import { notify, notifyPermission } from '../components/notify.js'
import { hmToMin } from './format.js'

const PRE_MIN = 5

// 習慣 1 件の段階（null＝知らせない）。純粋な関数（テストから直接呼べるよう公開している）
export function habitStage(startMin, endMin, nowMin) {
  if (startMin < 0) return null
  const diff = startMin - nowMin
  if (diff > 0 && diff <= PRE_MIN) return 'pre'
  if (diff > 0) return null
  const end = endMin < 0 ? startMin + 1 : endMin > startMin ? endMin : endMin + 1440
  return nowMin < end ? 'now' : null
}

export function useHabitNotifier(settings) {
  const notifyOn = settings.habit_notify ?? true
  const silent = !!settings.habit_silent
  const firedRef = useRef(new Set())   // 同じ通知を2回出さないための記録（日付｜開始｜名前｜段階）

  useEffect(() => {
    if (!notifyOn || silent || notifyPermission() === 'unsupported') return undefined
    let alive = true
    const tick = async () => {
      if (notifyPermission() !== 'granted') return
      let brief
      try { brief = await api.getBriefing() } catch { return }
      if (!alive) return
      const now = new Date()
      const nowMin = now.getHours() * 60 + now.getMinutes()
      for (const b of brief.timetable ?? []) {
        if (b.category !== '習慣') continue
        // 時刻でない値は -1（habitStage が「知らせない」「終わりなし」と扱う）
        const startMin = hmToMin(b.start) ?? -1
        const stage = habitStage(startMin, hmToMin(b.end) ?? -1, nowMin)
        if (!stage) continue
        const key = `${brief.date}|${b.start}|${b.title}|${stage}`
        if (firedRef.current.has(key)) continue
        firedRef.current.add(key)
        notify(stage === 'pre' ? `🔁 ${startMin - nowMin}分後に「${b.title}」` : `🔁 「${b.title}」の時間です`,
          `${b.start}〜${b.end}${stage === 'now' ? '　小窓でタイマーを回すと自動で完了になります' : ''}`)
      }
    }
    tick()
    const id = setInterval(tick, 60000)
    return () => { alive = false; clearInterval(id) }
  }, [notifyOn, silent])
}
