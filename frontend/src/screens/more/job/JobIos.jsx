// 💼 就活（夏インターン・本選考の管理）
// - 応募先カード（JobCard.jsx）：選考状況（本体の決まりの段階）・優先度（高/中/低）・提出した内容・メモ・書類・日程
// - 日程：説明会/面接/インターン期間（期間ものは終了日つき）
// - 日程が被ったら上部に警告カードを表示（応募先の優先度の高い順に並ぶ）
// - Googleカレンダーには 💼 付きで自動送信される（ブリッジ接続後）
// 書き込みは act（useAsyncAction）を通す：実行中の 2 回目を受け付けず、失敗は「⚠️ 理由」で知らせ、成功したら一覧を読み直す
import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../../../api.js'
import { confirmDialog } from '../../../lib/confirm.js'
import { usePolicy } from '../../../lib/sharedPoll.js'
import { useAsyncAction } from '../../../lib/useAsyncAction.js'
import { SoftSheet } from '../../shared/parts.jsx'
import JobCalendar from './JobCalendar.jsx'
import JobCard from './JobCard.jsx'
import { JobSheetBody, QuickAdd, StandaloneEvents } from './JobForms.jsx'
import { ChoiceBadge, EMPTY_FORM, fmtSpan } from './jobParts.jsx'

const VIEWS = [['list', '一覧'], ['calendar', 'カレンダー']]
const formOf = (a) => ({ company: a.company, title: a.title, kind: a.kind, status: a.status,
                         priority: a.priority, submitted: a.submitted, note: a.note })

function JobIos({ showToast }) {
  const policy = usePolicy()
  const [data, setData] = useState(null)       // /api/jobs の返事
  const [sheet, setSheet] = useState(null)     // null / {mode:'new'} / {mode:'edit', app}
  const [form, setForm] = useState(EMPTY_FORM)
  const [openId, setOpenId] = useState(null)   // 詳細を開いている応募先ID
  const [view, setView] = useState('list')     // 'list' | 'calendar'
  const [run, busy] = useAsyncAction(showToast)
  const sheetFrom = useRef(null)               // シートを開いたボタン（そこから開いて、そこへ戻る）

  const reload = useCallback(async () => { setData(await api.getJobs()) }, [])
  // 最初の表示で 1 回読む（裏の読み込みなので失敗は知らせない）
  useEffect(() => { reload().catch(() => {}) }, [reload])
  // 書き込み → 一覧を読み直す。戻り値は useAsyncAction の run と同じ（{ ok, value }）
  const act = useCallback((fn, success, errorPrefix) => run(async () => {
    const v = await fn()
    await reload()
    return v
  }, success, errorPrefix), [run, reload])

  const apps = data?.applications ?? []
  const statuses = data?.statuses ?? policy.job_statuses   // 読むまでは本体の決まり（/api/policy）
  const conflicts = data?.conflicts ?? []
  const standalone = data?.standalone ?? []

  const openNew = () => { setForm(EMPTY_FORM); setSheet({ mode: 'new' }) }
  const openEdit = (a) => { setForm(formOf(a)); setSheet({ mode: 'edit', app: a }) }
  const save = async () => {
    if (!form.company.trim()) { showToast?.('会社名を入力してください'); return }
    const r = await act(() => (sheet.mode === 'new' ? api.addJob(form) : api.updateJob(sheet.app.id, form)), '保存しました')
    if (!r.ok) return
    if (sheet.mode === 'new') setOpenId(r.value.id)  // 登録した直後にカードを開く → その場で日程やESを入力できる
    setSheet(null)
  }
  const remove = async (a) => {
    if (!(await confirmDialog(`「${a.company}」を日程ごと削除しますか？`, { ok: '削除', danger: true }))) return
    act(() => api.deleteJob(a.id))
  }
  const setStatus = (a, status) => act(() => api.updateJob(a.id, { ...formOf(a), status }))

  const card = (a) => (
    <JobCard key={a.id} app={a} statuses={statuses} open={openId === a.id}
             onToggle={() => setOpenId(openId === a.id ? null : a.id)}
             onEdit={() => openEdit(a)} onRemove={() => remove(a)} onStatus={(s) => setStatus(a, s)}
             act={act} busy={busy} showToast={showToast} />
  )
  const interns = apps.filter((a) => a.kind === 'intern')
  const fulls = apps.filter((a) => a.kind === 'fulltime')

  return (
    <div className="job-ios">
      <h1 className="ios-large-title">就活</h1>

      {/* 日程の被り警告（応募先の優先度の高い順） */}
      {conflicts.map((c) => (
        <div key={c.dates + c.events.map((e) => e.id).join(',')} className="job-conflict">
          <div className="job-conflict-title">⚠️ 日程が被っています（{c.dates}）</div>
          {c.events.map((e, j) => (
            <div key={e.id} className="job-conflict-row">
              <span className={'job-pri p' + (e.priority ?? 2)}>{j + 1}位 優先{e.priorityLabel}</span>
              <span>{e.company || '（就活予定）'} {e.label}（{fmtSpan(e)}）<ChoiceBadge choice={e.choice} /></span>
            </div>
          ))}
          <div className="caption">↑ 上を優先する想定の並びです（優先度は各カードの✏️編集で変更）</div>
        </div>
      ))}

      {/* 表示切替：一覧 ⇄ カレンダー */}
      <div className="seg job-seg">
        {VIEWS.map(([v, l]) => (
          <button key={v} type="button" className={'seg-btn' + (view === v ? ' on' : '')}
                  onClick={() => setView(v)}>{l}</button>
        ))}
      </div>

      {view === 'calendar' && <JobCalendar />}

      {view === 'list' && <>
        <QuickAdd act={act} busy={busy} showToast={showToast} />
        <button ref={sheetFrom} type="button" className="primary job-add" onClick={openNew}>＋ 応募先を追加</button>
        <StandaloneEvents items={standalone} act={act} busy={busy} showToast={showToast} />

        <h2 className="ios-section-title">夏インターン（{interns.length}）</h2>
        {interns.length === 0 && <div className="caption job-empty">まだ登録がありません</div>}
        {interns.map(card)}

        <h2 className="ios-section-title">本選考（{fulls.length}）</h2>
        {fulls.length === 0 && <div className="caption job-empty">まだ登録がありません</div>}
        {fulls.map(card)}
      </>}

      {/* 追加・編集シート（ほかの画面と同じシート。Esc・背景・下へ引っぱると閉じる） */}
      <SoftSheet open={!!sheet} onClose={() => setSheet(null)} originRef={sheetFrom}
                 title={sheet?.mode === 'edit' ? `${sheet.app.company} を編集` : '応募先を追加'}>
        {sheet && (
          <JobSheetBody form={form} setForm={setForm} statuses={statuses} busy={busy}
                        onSave={save} onCancel={() => setSheet(null)} />
        )}
      </SoftSheet>
    </div>
  )
}

export default JobIos
