// 🗓 月カレンダーのデータと操作（見せ方は CalSoft.jsx）＋ 曜日振替
// - 日を選ぶ → その日の予定・期限・就活、予定の追加、曜日振替（祝日扱い/◯曜日程）、「今日」タブへ
// - Google 連携の設定は GcalSection.jsx（CalSoft の「…」から開くシート）
// CalSoft へ渡す ctx は useMemo でまとめ、中身が変わったときだけ新しくする
// タブバーの「カレンダー」から IosShell が直接開く（見出しも CalSoft の中で描く）
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as api from '../../api.js'
import { parseYmd, ym } from '../../lib/format.js'
import { runAction } from '../../lib/useAsyncAction.js'
import { useLatestRequest } from '../../lib/useLatestRequest.js'
import { useToday } from '../../lib/useToday.js'
import { useTabKeys } from '../../lib/useTabKeys.js'
import CalSoft from './CalSoft.jsx'
import { confirmDialog } from '../../lib/confirm.js'

// 見せ方は CalSoft に任せる
function CalendarMonth({ onOpenDay, settings, onSettingsChange, showToast }) {
  const todayStr = useToday()
  const [offset, setOffset] = useState(0)   // 0=今月
  const [data, setData] = useState(null)
  const [sel, setSel] = useState(null)      // 選択中の日付 "YYYY-MM-DD"
  const [selDetail, setSelDetail] = useState(null) // 選択日の詳細（/api/life/day）

  // 選んだ日の詳細。返事が届く前に別の日を選んだら、前の日の返事は使わない
  const selRef = useRef(sel)
  useEffect(() => { selRef.current = sel }, [sel])
  const loadDetail = useCallback((date) => api.getLifeDay(date).then((d) => {
    if (selRef.current === date) setSelDetail(d)
  }), [])
  // 日付を選ぶと、その日の時間割・予定・実績を時刻順の一覧で見られるようにする
  useEffect(() => {
    setSelDetail(null)
    if (sel) loadDetail(sel).catch(() => {})
  }, [sel, loadDetail])

  useTabKeys('cal', setOffset)   // ⌨️ ←→＝前月／翌月・T＝今月へ（カレンダーのタブを表示中だけ）

  const base = useMemo(() => {
    const b = parseYmd(todayStr)
    b.setDate(1)
    b.setMonth(b.getMonth() + offset)
    return b
  }, [todayStr, offset])
  const month = ym(base)

  // 月を素早く切り替えたとき、前の月の返事があとから届いても使わない
  const begin = useLatestRequest()
  const reload = useCallback(() => {
    const isLatest = begin()
    api.getLifeCalendar(month).then((d) => { if (isLatest()) setData(d) }).catch(() => {})
  }, [month, begin])
  // 月を開いたときに今日（ほかの月は 1 日）を選んだ状態にする（右の予定が空にならないように）
  const autoSel = offset === 0 ? todayStr : `${month}-01`
  useEffect(() => { reload(); setSel(autoSel) }, [reload, autoSel])

  const days = useMemo(() => data?.days ?? [], [data])
  const lead = days.length ? days[0].weekday : 0  // 月曜=0 起点の空白数
  const selDay = days.find((d) => d.date === sel)

  const setOverride = useCallback((mode, weekday = null) => runAction(showToast, async () => {
    await api.setDayOverride({ date: sel, mode, weekday })
    reload()
  }, mode === 'clear' ? '振替を取り消しました' : '曜日振替を設定しました ✅（Googleカレンダーは「今すぐ同期」で反映）'), [showToast, sel, reload])
  // 予定の完了チェック（ホームの消化率バーに反映）・削除
  const toggleEventDone = useCallback((it, checked) => runAction(showToast, async () => {
    await api.setLifeEventDone(it.id, checked)
    await loadDetail(sel)
  }), [loadDetail, sel, showToast])
  const deleteEvent = useCallback(async (it) => {
    // 削除は必ず確認（誤タップ対策。アプリ全体で統一）
    if (!await confirmDialog(`「${it.title}」を削除しますか？`)) return
    await runAction(showToast, async () => {
      await api.deleteLifeEvent(it.id)
      reload()
      await loadDetail(sel)
    }, '削除しました 🗑')
  }, [reload, loadDetail, sel, showToast])
  // 予定の追加（CalSoft のシートの EventForm から）
  const addEvent = useCallback(async (v) => {
    await api.addLifeEvent({ date: v.date, start: v.start, end: v.end, title: v.title, category: v.category })
    reload()
    loadDetail(v.date).catch(() => { /* 表示は次回選択時に更新 */ })
    showToast(`${v.date} に予定を追加しました ✅`)
  }, [reload, loadDetail, showToast])

  // 見出しの「…」› 週間コピー：今日から 7 日分の予定と期限つき項目を、貼り付けられる文字で
  const onCopyWeek = useCallback(() => runAction(showToast, async () => {
    const r = await api.getWeekText()
    await navigator.clipboard.writeText(r.text)
  }, '📋 週間予定と期限つき項目をコピーしました（そのまま貼り付けOK）', 'コピーに失敗しました'), [showToast])

  const ctx = useMemo(() => ({
    offset, setOffset, base, month, todayStr, days, lead, sel, setSel, selDay, selDetail,
    setOverride, toggleEventDone, deleteEvent, addEvent, onOpenDay, onCopyWeek, reload,
    settings, onSettingsChange, showToast,
  }), [offset, base, month, todayStr, days, lead, sel, selDay, selDetail, setOverride, toggleEventDone, deleteEvent,
    addEvent, onOpenDay, onCopyWeek, reload, settings, onSettingsChange, showToast])
  return <CalSoft ctx={ctx} />
}

export default CalendarMonth
