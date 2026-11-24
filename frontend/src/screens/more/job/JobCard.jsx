// 応募先 1 社のカード：見出し（会社名・優先度・状況）と、開いたときの詳細（状況の変更・提出した内容・書類・日程）
// 書き込みはすべて親（JobIos.jsx）の act（useAsyncAction の run と同じ形）を通す（実行中の 2 回目を受け付けない・失敗を知らせる）
import { useState } from 'react'
import * as api from '../../../api.js'
import { confirmDialog } from '../../../lib/confirm.js'
import { ChoiceBadge, ChoiceSelect, EMPTY_EVENT, StatusChips, fmtSpan, statusColor } from './jobParts.jsx'

// 🗂 書類・メモ（タイトルは自由。ESや面接メモなど。クリックで開閉。中身は欄の外を押したときに保存）
function JobDocs({ app, act, busy, showToast }) {
  const [docTitle, setDocTitle] = useState('')
  const removeDoc = async (ev, d) => {
    ev.preventDefault()
    ev.stopPropagation()
    if (!(await confirmDialog(`「${d.title}」を削除しますか？`))) return
    act(() => api.deleteJobDoc(d.id))
  }
  const saveDoc = (d, body) => {
    if (body === d.body) return
    act(() => api.updateJobDoc(d.id, { title: d.title, body }), '', `「${d.title}」を保存できませんでした`)
  }
  const addDoc = async () => {
    const title = docTitle.trim()
    if (!title) { showToast?.('タイトルを入力してください'); return }
    const r = await act(() => api.addJobDoc({ applicationId: app.id, title, body: '' }))
    if (r.ok) setDocTitle('')
  }
  return (
    <div className="job-block">
      <div className="caption">🗂 書類・メモ（タイトルをクリックで開閉。中身はその場で編集→自動保存）</div>
      {(app.docs ?? []).map((d) => (
        <details key={d.id} className="job-doc">
          <summary className="job-doc-head">
            <span>📄 {d.title}</span>
            <button type="button" className="icon" aria-label={`${d.title} を削除`} onClick={(ev) => removeDoc(ev, d)}>🗑</button>
          </summary>
          <textarea className="job-doc-body" rows={6} defaultValue={d.body}
                    placeholder="ここに本文（保存は自動：欄の外をクリックしたとき）"
                    onBlur={(ev) => saveDoc(d, ev.target.value)} />
        </details>
      ))}
      <div className="edit-row">
        <input type="text" value={docTitle}
               placeholder="タイトルを自分で決める（例: ES、一次面接メモ、逆質問）"
               onChange={(e) => setDocTitle(e.target.value)} />
        <button type="button" className="small" onClick={addDoc} disabled={busy}>＋ 作成</button>
      </div>
    </div>
  )
}

// 📅 日程の一覧と追加
function JobEvents({ app, act, busy, showToast }) {
  const [evForm, setEvForm] = useState(EMPTY_EVENT)
  const set = (k) => (e) => setEvForm((f) => ({ ...f, [k]: e.target.value }))
  const addEvent = async () => {
    if (!evForm.date) { showToast?.('日付を入力してください'); return }
    const r = await act(() => api.addJobEvent({ applicationId: app.id, ...evForm }))
    if (r.ok) setEvForm(EMPTY_EVENT)
  }
  return (
    <div className="job-block">
      <div className="caption">
        📅 日程（期間ものは終了日も。候補日が複数あるときは「第N希望」を付けると希望順に並びます）
      </div>
      {app.events.map((e) => (
        <div key={e.id} className="job-event-row">
          <span>
            {e.label || '日程'}｜{fmtSpan(e)} <ChoiceBadge choice={e.choice} />
          </span>
          <button type="button" className="icon" aria-label="この日程を削除" onClick={() => act(() => api.deleteJobEvent(e.id))}>✕</button>
        </div>
      ))}
      <div className="edit-row">
        <input type="text" placeholder="例: 一次面接 / インターン本番" value={evForm.label} onChange={set('label')} />
        <ChoiceSelect value={evForm.choice} onChange={(v) => setEvForm((f) => ({ ...f, choice: v }))} />
      </div>
      <div className="edit-row">
        <input type="date" value={evForm.date} onChange={set('date')} aria-label="日付" />
        <span>〜</span>
        <input type="date" value={evForm.endDate} onChange={set('endDate')} aria-label="終了日" />
      </div>
      <div className="edit-row">
        <input type="time" value={evForm.start} onChange={set('start')} aria-label="開始" />
        <span>〜</span>
        <input type="time" value={evForm.end} onChange={set('end')} aria-label="終了" />
        <button type="button" className="small" onClick={addEvent} disabled={busy}>＋ 追加</button>
      </div>
    </div>
  )
}

export default function JobCard({ app: a, statuses, open, onToggle, onEdit, onRemove, onStatus, act, busy, showToast }) {
  return (
    <div className="job-card">
      <button type="button" className="job-head" onClick={onToggle} aria-expanded={open}>
        <div className="job-titles">
          <div className="job-company">
            {a.company}
            <span className={'job-pri p' + a.priority}>優先{a.priorityLabel}</span>
          </div>
          {a.title && <div className="job-role">{a.title}</div>}
          {/* メモはタイトルのすぐ下に（閉じていても1行見える） */}
          {a.note && <div className="job-note-preview">📝 {a.note}</div>}
        </div>
        <span className="job-status" style={{ '--job-c': statusColor(a.status) }}>
          {a.status}
        </span>
      </button>

      {/* 次の日程（閉じていても見える） */}
      {a.events.length > 0 && (
        <div className="job-next">
          📅 {a.events[0].label || '日程'}：{fmtSpan(a.events[0])}
          {a.events.length > 1 && ` ほか${a.events.length - 1}件`}
        </div>
      )}

      {open && (
        <div className="job-detail">
          {/* 選考状況をその場で進める（選択中は色付き＋●） */}
          <div className="caption">選考状況（タップで変更・色が付いているのが今の状況）</div>
          <StatusChips statuses={statuses} value={a.status} onPick={onStatus} />

          {a.submitted && (
            <div className="job-block">
              <div className="caption">📄 提出した内容</div>
              <div className="job-block-body">{a.submitted}</div>
            </div>
          )}
          {a.note && (
            <div className="job-block">
              <div className="caption">📝 メモ</div>
              <div className="job-block-body">{a.note}</div>
            </div>
          )}

          <JobDocs app={a} act={act} busy={busy} showToast={showToast} />
          <JobEvents app={a} act={act} busy={busy} showToast={showToast} />

          <div className="job-actions">
            <button type="button" className="small" onClick={onEdit}>✏️ 編集</button>
            <button type="button" className="small job-danger" onClick={onRemove}>🗑 削除</button>
          </div>
        </div>
      )}
    </div>
  )
}
