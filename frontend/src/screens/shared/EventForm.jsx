// 予定・実績・時間割の追加フォーム（今日タブ・カレンダー・時間割で同じものを使う）
// 1 行目：［日付］開始〜終了・カテゴリ　2 行目：名前［メモ／教室］追加［✕］
// - onSubmit({ date, start, end, title, category, extra }) は Promise を返す。失敗は「⚠️ 理由」で知らせ、入力は消さない
// - 成功の知らせは呼び出し側が（本体の返事を待ってから）出す
import { useState } from 'react'
import { useAsyncAction } from '../../lib/useAsyncAction.js'

export default function EventForm({
  date, showDate = false, start: start0 = '12:00', end: end0 = '13:00', category: cat0, categories,
  titlePlaceholder, extra, onSubmit, onCancel, showToast, autoFocus = false,
}) {
  const [targetDate, setTargetDate] = useState(date)
  const [start, setStart] = useState(start0)
  const [end, setEnd] = useState(end0)
  const [title, setTitle] = useState('')
  const [extraText, setExtraText] = useState('')
  const [category, setCategory] = useState(cat0 ?? categories[0])
  const [run, busy] = useAsyncAction(showToast)

  const submit = async (e) => {
    e.preventDefault()
    if (!title.trim()) return
    const r = await run(() => onSubmit({ date: targetDate, start, end, title: title.trim(), category, extra: extraText.trim() }))
    if (r.ok) setTitle('')
  }

  return (
    <form onSubmit={submit} className="life-form">
      <div className="edit-row">
        {showDate && <input type="date" value={targetDate} aria-label="日付" onChange={(e) => setTargetDate(e.target.value)} />}
        <input type="time" value={start} aria-label="開始" onChange={(e) => setStart(e.target.value)} />
        〜
        <input type="time" value={end} aria-label="終了" onChange={(e) => setEnd(e.target.value)} />
        <select value={category} aria-label="カテゴリ" onChange={(e) => setCategory(e.target.value)}>
          {categories.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      </div>
      <div className="edit-row">
        <input type="text" autoFocus={autoFocus} value={title} aria-label="名前" onChange={(e) => setTitle(e.target.value)}
               placeholder={titlePlaceholder} />
        {extra && (
          <input type="text" value={extraText} aria-label={extra.label} onChange={(e) => setExtraText(e.target.value)}
                 style={extra.style} placeholder={extra.placeholder} />
        )}
        <button type="submit" disabled={busy}>追加</button>
        {onCancel && <button type="button" className="icon" onClick={onCancel} aria-label="閉じる">✕</button>}
      </div>
    </form>
  )
}
