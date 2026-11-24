// 就活の入力欄：気になる企業のメモ・会社に紐づかない予定・応募先の追加／編集（シートの中身）
// 書き込みは親（JobIos.jsx）の act（useAsyncAction の run と同じ形）を通す
import { useState } from 'react'
import * as api from '../../../api.js'
import { ChoiceBadge, ChoiceSelect, EMPTY_EVENT, EMPTY_FORM, KINDS, PRIORITIES, StatusChips, fmtSpan } from './jobParts.jsx'

// 🔖 応募を考えている企業をサッとメモ（会社名だけでOK → 「気になる」に入る）
export function QuickAdd({ act, busy, showToast }) {
  const [quick, setQuick] = useState({ company: '', note: '' })
  const add = async () => {
    const company = quick.company.trim()
    if (!company) { showToast?.('会社名を入力してください'); return }
    const r = await act(() => api.addJob({ ...EMPTY_FORM, company, status: '気になる', note: quick.note.trim() }),
      '「気になる」に追加しました ✅')
    if (r.ok) setQuick({ company: '', note: '' })
  }
  return (
    <div className="job-card">
      <div className="caption">🔖 応募を考えている企業をメモ（会社名だけでOK・「気になる」に入ります）</div>
      <div className="edit-row">
        <input type="text" placeholder="会社名" value={quick.company} className="u-w160" aria-label="会社名"
               onChange={(e) => setQuick((q) => ({ ...q, company: e.target.value }))} />
        <input type="text" placeholder="メモ（例: 夏インターン締切7/25・友達の紹介）" value={quick.note} className="u-flex1" aria-label="メモ"
               onChange={(e) => setQuick((q) => ({ ...q, note: e.target.value }))} />
        <button type="button" className="small" onClick={add} disabled={busy}>＋ 追加</button>
      </div>
    </div>
  )
}

// 会社に紐づかない就活予定（合同説明会・就活イベントなど）
export function StandaloneEvents({ items, act, busy, showToast }) {
  const [form, setForm] = useState(EMPTY_EVENT)
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }))
  const add = async () => {
    if (!form.date) { showToast?.('日付を入力してください'); return }
    if (!form.label.trim()) { showToast?.('予定の名前を入力してください'); return }
    const r = await act(() => api.addJobEvent({ applicationId: 0, ...form }))
    if (r.ok) setForm(EMPTY_EVENT)
  }
  return (
    <>
      <h2 className="ios-section-title">就活の予定（会社に紐づかないもの・{items.length}）</h2>
      <div className="job-card">
        {items.length === 0 && <div className="caption">合同説明会・就活イベントなどはここに追加できます。</div>}
        {items.map((e) => (
          <div key={e.id} className="job-event-row">
            <span>{e.label || '予定'}｜{fmtSpan(e)} <ChoiceBadge choice={e.choice} /></span>
            <button type="button" className="icon" aria-label="この予定を削除" onClick={() => act(() => api.deleteJobEvent(e.id))}>✕</button>
          </div>
        ))}
        <div className="edit-row">
          <input type="text" placeholder="例: 合同説明会（長野）" value={form.label} className="u-flex1" aria-label="予定の名前"
                 onChange={set('label')} />
          <ChoiceSelect value={form.choice} onChange={(v) => setForm((f) => ({ ...f, choice: v }))} />
        </div>
        <div className="edit-row">
          <input type="date" value={form.date} onChange={set('date')} aria-label="日付" />
          <span>〜</span>
          <input type="date" value={form.endDate} onChange={set('endDate')} aria-label="終了日" />
          <input type="time" value={form.start} onChange={set('start')} aria-label="開始" />
          <span>〜</span>
          <input type="time" value={form.end} onChange={set('end')} aria-label="終了" />
          <button type="button" className="small" onClick={add} disabled={busy}>＋ 追加</button>
        </div>
      </div>
    </>
  )
}

// 応募先の追加・編集（シートの中身）。form は親が持つ（シートを開くときに中身を入れる）
export function JobSheetBody({ form, setForm, statuses, onSave, onCancel, busy }) {
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }))
  return (
    <div className="job-sheet-body">
      <div className="caption">会社名（必須）</div>
      <div className="edit-row">
        <input type="text" value={form.company} aria-label="会社名" onChange={set('company')} />
      </div>

      <div className="caption">職種・コース名</div>
      <div className="edit-row">
        <input type="text" value={form.title} placeholder="例: エンジニア職 5daysインターン" aria-label="職種・コース名"
               onChange={set('title')} />
      </div>

      <div className="caption">種別</div>
      <div className="seg">
        {KINDS.map((k) => (
          <button key={k.value} type="button"
                  className={'seg-btn' + (form.kind === k.value ? ' on' : '')}
                  onClick={() => setForm((f) => ({ ...f, kind: k.value }))}>{k.label}</button>
        ))}
      </div>

      <div className="caption">選考状況（色が付いているのが選択中）</div>
      <StatusChips statuses={statuses} value={form.status} onPick={(s) => setForm((f) => ({ ...f, status: s }))} />

      <div className="caption">優先度（日程が被ったときに優先する順）</div>
      <div className="seg">
        {PRIORITIES.map((p) => (
          <button key={p.value} type="button"
                  className={'seg-btn' + (form.priority === p.value ? ' on' : '')}
                  onClick={() => setForm((f) => ({ ...f, priority: p.value }))}>{p.label}</button>
        ))}
      </div>

      <div className="caption">提出した内容（ES・ポートフォリオなど）</div>
      <div className="edit-row">
        <textarea rows={4} value={form.submitted} aria-label="提出した内容"
                  placeholder="例: 6/20 ES提出（ガクチカ=時間管理アプリ開発 / 志望動機=…）"
                  onChange={set('submitted')} />
      </div>

      <div className="caption">メモ</div>
      <div className="edit-row">
        <textarea rows={2} value={form.note} aria-label="メモ" onChange={set('note')} />
      </div>

      <div className="job-actions">
        <button type="button" className="primary" onClick={onSave} disabled={busy}>保存</button>
        <button type="button" className="small" onClick={onCancel}>キャンセル</button>
      </div>
    </div>
  )
}
