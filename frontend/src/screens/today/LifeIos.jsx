// 📅 「今日」タブのデータと操作（見せ方は LifeSoft.jsx）
// - 日付を前後に移動しながら、その日の予定・記録・まとめを見る
// - 単発の予定・手入力の実績を登録できる（時間割は その他 › 時間割＝ScheduleEditor.jsx）
// - 勉強アプリの記録（ルーレット・集中モード・小窓）は自動でここに合流する
// カレンダータブ・ルーレット項目・時間割の画面はそれぞれのファイル（CalendarTab / RoulettePage / ScheduleEditor）
// 見せる部品へ渡す ctx は useMemo でまとめ、中身が変わったときだけ新しくする
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as api from '../../api.js'
import { useNow } from '../../lib/useNow.js'
import { addDays, daysBetween, parseYmd, ymd } from '../../lib/format.js'
import { normalizeDayItems } from '../../lib/schedule.js'
import { errorText } from '../../lib/useAsyncAction.js'
import { useLatestRequest } from '../../lib/useLatestRequest.js'
import { useToday } from '../../lib/useToday.js'
import WeekReport from './WeekReport.jsx'
import LifeSoft from './LifeSoft.jsx'
import { dayModel } from './dayModel.js'
import { confirmDialog } from '../../lib/confirm.js'

function LifeIos({ settings, onSettingsChange, showToast, resetTick, jumpDate, jumpTick }) {
  const today = useToday()
  const [offset, setOffset] = useState(0)  // 0=今日, -1=昨日 ...
  const [day, setDay] = useState(null)
  const [presence, setPresence] = useState(null) // 📷 その日の在席（F22。オフなら enabled=false）
  const [adding, setAdding] = useState(null) // 'entry' | 'event' | null
  const [page, setPage] = useState('main')   // 'main' | 'week'
  // 最初は「予定」（一覧＋空き時間）を出す（依頼者の決定）
  const [view, setView] = useState('list') // 'list'（予定） | 'record'（記録） | 'summary'（まとめ）
  const [filterCat, setFilterCat] = useState('all') // 📋一覧のカテゴリ絞り込み

  // ⌨️ キーボード操作（ライフタブ表示中のみ）：←→=前日/翌日・T=今日へ
  useEffect(() => {
    const h = (e) => {
      if (e.detail?.tab !== 'life') return
      if (e.detail.key === 'ArrowLeft') setOffset((o) => o - 1)
      if (e.detail.key === 'ArrowRight') setOffset((o) => o + 1)
      if (e.detail.key === 't' || e.detail.key === 'T') setOffset(0)
    }
    window.addEventListener('fc-key', h)
    return () => window.removeEventListener('fc-key', h)
  }, [])

  const d = useMemo(() => addDays(parseYmd(today), offset), [today, offset])
  const date = ymd(d)

  // 日付を素早く切り替えたとき、前の日の返事があとから届いても使わない
  const begin = useLatestRequest()
  const reload = useCallback(() => {
    const isLatest = begin()
    api.getLifeDay(date).then((x) => { if (isLatest()) setDay(x) }).catch(() => {})
    api.getPresenceDay(date).then((p) => { if (isLatest()) setPresence(p) }).catch(() => { if (isLatest()) setPresence(null) })
  }, [date, begin])
  useEffect(() => { reload() }, [reload])

  // タブバーの「今日」を押すたびに初期状態（今日）へ戻す
  useEffect(() => {
    if (!resetTick) return // 初回マウント時は何もしない
    setPage('main')
    setAdding(null)
    setOffset(0)
  }, [resetTick])

  // 🗓 カレンダータブで日付を選んだとき、その日をここで開く
  // （ref で「新しいジャンプ要求のときだけ」動かす：タブ押下の作り直し時に古い日付へ飛ばないため）
  const jumpRef = useRef(jumpTick)
  useEffect(() => {
    if (jumpTick === jumpRef.current || !jumpDate) return
    jumpRef.current = jumpTick
    if (!Number.isNaN(parseYmd(jumpDate).getTime())) {
      setOffset(daysBetween(today, jumpDate))
      setPage('main')
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps -- 新しいジャンプ要求（jumpTick）のときだけ動かす
  }, [jumpTick])

  // その日の 1 日の形（起きている時間・空き時間）：予定・記録・まとめで同じものを使う（30 秒ごとに「いま」を進める）
  const now = useNow(30000)
  const nd = new Date(now)
  const nowMin = nd.getHours() * 60 + nd.getMinutes()
  const isToday = offset === 0

  // 予定（時間割・単発・Google・Notion）と実績（手入力・勉強記録）を 1 本の一覧に（時刻順）
  const items = useMemo(() => normalizeDayItems(day), [day])
  const model = useMemo(() => dayModel(items, isToday, nowMin), [items, isToday, nowMin])

  // 操作
  // 実績／単発の予定を追加（EventForm から。日付を変えれば先の日の予定・過去の日の実績も入れられる）
  const addRecord = useCallback(async (kind, v) => {
    const body = { date: v.date, start: v.start, end: v.end, title: v.title, category: v.category }
    if (kind === 'event') await api.addLifeEvent({ ...body, note: v.extra })
    else await api.addLifeEntry(body)
    setAdding(null)
    reload()
    showToast(v.date !== date
      ? `${v.date} に追加しました ✅（日付を移動すると確認できます）`
      : '追加しました ✅')
  }, [date, reload, showToast])
  // 大学の授業（時間割由来）はその日だけの休講にできる
  const toggleCancel = useCallback(async (it) => {
    try {
      await api.toggleCancellation(date, it.id)
      reload()
    } catch (err) { showToast(errorText(err)) }
  }, [date, reload, showToast])
  const deleteItem = useCallback(async (it) => {
    // 削除は必ず確認（誤タップ対策。アプリ全体で統一）
    if (!await confirmDialog(`「${it.title}」を削除しますか？`)) return
    try {
      if (it.kind === 'event') await api.deleteLifeEvent(it.id)
      else await api.deleteLifeEntry(it.id)
      reload()
      showToast('削除しました 🗑')
    } catch (err) { showToast(errorText(err)) }
  }, [reload, showToast])

  // 見せ方は LifeSoft.jsx。データと操作は上のものをそのまま渡す
  const ctx = useMemo(() => ({
    d, date, offset, setOffset, day, presence, adding, setAdding, view, setView, filterCat, setFilterCat,
    items, model, isToday, nowMin, settings, onSettingsChange, showToast, setPage, addRecord, toggleCancel, deleteItem,
  }), [d, date, offset, day, presence, adding, view, filterCat, items, model, isToday, nowMin, settings, onSettingsChange,
    showToast, addRecord, toggleCancel, deleteItem])

  if (page === 'week') {
    // やわらかい見た目の中に置く
    return <div className="sft sft-skin sft-week"><WeekReport onBack={() => setPage('main')} /></div>
  }
  return <LifeSoft ctx={ctx} />
}

export default LifeIos
