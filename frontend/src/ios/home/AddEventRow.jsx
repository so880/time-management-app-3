// 「予定を追加」の行（押すとその場で入力欄に変わる）。追加の処理は home/useHome.js の useHomeEventForm
import { IconPlus } from './icons.jsx'

export default function AddEventRow({ form, open, setOpen }) {
  const { evForm, setEvForm, addEv } = form
  if (!open) {
    return (
      <button type="button" className="hm-row hm-row-btn" onClick={() => setOpen(true)}>
        <span className="hm-row-lead"><IconPlus className="hm-ic-s" /></span>
        <span className="hm-row-body"><span className="hm-row-title">予定を追加</span></span>
      </button>
    )
  }
  return (
    <div className="hm-row hm-add hd-add">
      <input type="text" className="hm-field hm-add-title" value={evForm.title} placeholder="予定の名前（例：美容院）" aria-label="予定の名前"
             autoFocus
             onKeyDown={(e) => { if (e.key === 'Enter') addEv() }}
             onChange={(e) => setEvForm({ ...evForm, title: e.target.value })} />
      <span className="hm-add-times">
        <input type="time" className="hm-field" value={evForm.start} aria-label="開始" onChange={(e) => setEvForm({ ...evForm, start: e.target.value })} />
        <span className="hm-add-sep">–</span>
        <input type="time" className="hm-field" value={evForm.end} aria-label="終了" onChange={(e) => setEvForm({ ...evForm, end: e.target.value })} />
        <button type="button" className="hm-text" onClick={() => setOpen(false)}>閉じる</button>
        <button type="button" className="hm-text hm-strong" onClick={addEv} disabled={!evForm.title.trim()}>追加</button>
      </span>
    </div>
  )
}
