// 就活の画面の小さな部品と決まった値（JobIos.jsx と同じフォルダの各部品で使う）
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
