// 就活の画面の小さな部品と決まった値（JobIos.jsx と同じフォルダの各部品で使う）
import { useState } from 'react'

export const PRIORITIES = [
  { value: 1, label: '高' },
  { value: 2, label: '中' },
  { value: 3, label: '低' },
]
export const KINDS = [
  { value: 'intern', label: '夏インターン' },
  { value: 'fulltime', label: '本選考' },
]
// 選考状況の色（styles/tokens.css のシステムカラー）。知らない状況は灰色
const STATUS_COLORS = {
  '気になる': 'var(--c-gray)', 'ES提出': 'var(--tint)', 'Webテスト': 'var(--c-indigo)',
  '日程調整': 'var(--c-teal)', '面接': 'var(--c-orange)', '内定': 'var(--c-green)', 'お見送り': 'var(--c-red)',
}
export const statusColor = (s) => STATUS_COLORS[s] || 'var(--c-gray)'

export const EMPTY_FORM = {
  company: '', title: '', kind: 'intern', status: '気になる',
  priority: 2, submitted: '', note: '',
}
export const EMPTY_EVENT = { label: '', date: '', endDate: '', start: '', end: '', choice: 0 }

// 日程の入力欄の中身（応募先の日程・会社に紐づかない予定で同じ形）。set('date') などを入力欄の onChange に渡す
export function useEventForm() {
  const [form, setForm] = useState(EMPTY_EVENT)
  return {
    form,
    set: (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value })),
    setChoice: (v) => setForm((f) => ({ ...f, choice: v })),
    reset: () => setForm(EMPTY_EVENT),
  }
}
// 日付の範囲・時刻の範囲（edit-row の中に置く）
export const DateRange = ({ form, set }) => (
  <>
    <input type="date" value={form.date} onChange={set('date')} aria-label="日付" />
    <span>〜</span>
    <input type="date" value={form.endDate} onChange={set('endDate')} aria-label="終了日" />
  </>
)
export const TimeRange = ({ form, set }) => (
  <>
    <input type="time" value={form.start} onChange={set('start')} aria-label="開始" />
    <span>〜</span>
    <input type="time" value={form.end} onChange={set('end')} aria-label="終了" />
  </>
)

// 日程の表示："2026-07-01 〜 2026-07-05"（期間）／"2026-07-01 13:00〜14:00"
export const fmtSpan = (e) =>
  e.endDate && e.endDate !== e.date
    ? `${e.date} 〜 ${e.endDate}`
    : e.date + (e.start ? ` ${e.start}${e.end ? `〜${e.end}` : ''}` : '')

// 選考状況チップ（選択中は状態色で塗って「押されている」ことが分かるように）
export function StatusChips({ statuses, value, onPick }) {
  return (
    <div className="job-chip-row">
      {statuses.map((s) => {
        const on = value === s
        return (
          <button key={s} type="button"
                  className={'sort-chip' + (on ? ' on job-chip-on' : '')}
                  style={on ? { '--job-c': statusColor(s) } : undefined}
                  onClick={() => onPick(s)}>
            {on ? '● ' : ''}{s}
          </button>
        )
      })}
    </div>
  )
}

// 「第N希望」バッジ（0=確定は表示なし）
export const ChoiceBadge = ({ choice }) =>
  choice > 0 ? <span className="job-choice">第{choice}希望</span> : null

// 登録した日程の 1 行（名前が空なら fallback）と削除ボタン
export function EventRow({ e, fallback, removeLabel, onRemove }) {
  return (
    <div className="job-event-row">
      <span>{e.label || fallback}｜{fmtSpan(e)} <ChoiceBadge choice={e.choice} /></span>
      <button type="button" className="icon" aria-label={removeLabel} onClick={onRemove}>✕</button>
    </div>
  )
}

// 希望順の選択（確定＝1つに決まった日程／第1〜第4希望＝候補日）
export function ChoiceSelect({ value, onChange }) {
  return (
    <select value={value} onChange={(e) => onChange(parseInt(e.target.value, 10))}
            title="候補日が複数あるときは第1希望・第2希望…を付けられます">
      <option value={0}>確定</option>
      {[1, 2, 3, 4].map((n) => <option key={n} value={n}>第{n}希望</option>)}
    </select>
  )
}
