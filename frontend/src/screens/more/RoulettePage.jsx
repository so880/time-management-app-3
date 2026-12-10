// 🎲 その他 › ルーレット項目（旧・課題＋通常勉強＋重点を統合）
// - タグ（就活/大学/私用/その他）・期限（任意）・重点（抽選3倍）・有効（抽選に出す）・進捗
// - 期限のある項目はカレンダーと「やること」に出る。100%で完了＝抽選から外れる
// - 毎週の項目（テンプレート）から週ごとのインスタンスが自動生成される
// - 変更は api.updateAssignmentFields（今の値の上に変更を重ねて全部送る。重点・抽選が消えないように）
import { useCallback, useEffect, useState } from 'react'
import * as api from '../../api.js'
import { DAY_NAMES, fmtMD } from '../../lib/format.js'
import { ROULETTE_TAGS } from '../../lib/categories.js'
import { errorText, runAction } from '../../lib/useAsyncAction.js'
import { confirmDialog } from '../../lib/confirm.js'
import { POLICY_FALLBACK } from '../../lib/constants.js'
import { usePolicy } from '../../lib/sharedPoll.js'

// 期限バッジ（あとN日/今日/期限切れ）
function DueBadge({ daysLeft, dueDate }) {
  let text, cls
  if (daysLeft == null) { text = dueDate; cls = '' }
  else if (daysLeft < 0) { text = `期限切れ ${-daysLeft}日`; cls = ' overdue' }
  else if (daysLeft === 0) { text = '今日まで！'; cls = ' urgent' }
  else if (daysLeft <= 2) { text = `あと${daysLeft}日`; cls = ' urgent' }
  else { text = `あと${daysLeft}日`; cls = '' }
  return <span className={'due-badge' + cls}>📅 {fmtMD(dueDate, true)}・{text}</span>
}

export default function RoulettePage({ showToast }) {
  const [items, setItems] = useState([])
  const deadlineDays = usePolicy()?.roulette_deadline_days ?? POLICY_FALLBACK.roulette_deadline_days
  const [recurring, setRecurring] = useState([])
  // タグ一覧（既定4つ＋起動画面で記入した追加タグ）。取れないときは既定4つ
  const [tagList, setTagList] = useState(ROULETTE_TAGS)
  const [title, setTitle] = useState('')
  const [due, setDue] = useState('')
  const [tag, setTag] = useState('その他')
  const [focus, setFocus] = useState(false)
  const [filterCat, setFilterCat] = useState('all') // 一覧の絞り込み
  const [showDone, setShowDone] = useState(false)
  const [recTitle, setRecTitle] = useState('')
  const [recWd, setRecWd] = useState(0)

  const reload = useCallback(() => {
    api.getAssignments().then(setItems).catch(() => {})
    api.getRecurringAssignments().then(setRecurring).catch(() => {})
    api.getRouletteTags().then((ts) => setTagList(ts.map((t) => [t.name, t.icon]))).catch(() => {})
  }, [])
  useEffect(() => { reload() }, [reload])
  // 1 回の操作：本体の返事を待ってから読み直す。失敗は理由を知らせる
  const act = (fn, success) => runAction(showToast, async () => { const r = await fn(); reload(); return r }, success)

  const addRecurring = async (e) => {
    e.preventDefault()
    if (!recTitle.trim()) return
    const r = await act(() => api.addRecurringAssignment({ title: recTitle.trim(), weekday: recWd }), '毎週の項目を登録しました 🔁')
    if (r.ok) setRecTitle('')
  }
  const updateRecurring = (r, changes) => api.updateRecurringAssignment(r.id, { ...r, ...changes })
    .then(reload).catch((err) => showToast(errorText(err)))

  const add = async (e) => {
    e.preventDefault()
    if (!title.trim()) return
    const r = await act(() => api.addAssignment({ title: title.trim(), due_date: due, category: tag, focus, enabled: true }), '追加しました ✅')
    if (r.ok) { setTitle(''); setDue(''); setFocus(false) }
  }

  const save = (it, changes) => act(() => api.updateAssignmentFields(it, changes))
  const remove = async (it) => {
    if (!await confirmDialog(`「${it.title}」を削除しますか？`)) return
    act(() => api.deleteAssignment(it.id))
  }

  const visible = items
    .filter((it) => filterCat === 'all' || (it.category ?? 'その他') === filterCat)
    .filter((it) => showDone || !it.done)

  return (
    <div className="page-anim">
      <h2 className="ios-section-title">
        <span className="r-icon">🎲</span>
        ルーレット項目
      </h2>
      <div className="caption u-mb10">
        勉強の抽選（ホームの「次の1つ」）は、シートのやることとここの項目から出ます（未完了で有効なもの。<strong>重点は3倍</strong>、期限が近いほど最大3倍出やすい）。
        出す順番：今日の必須 → シートの締め切りが近いもの → 期限切れ〜{deadlineDays}日後（シートの今週の分も） → それより先 → 期限なし。前の順番に1つでもあれば、そこからだけ出ます。期限なしの項目は、ほかが全部ないときだけ出ます。
        Notion の「やること」から取り込んだ項目は、名前・期限などを Notion で変えます（ここでは完了と「抽選」だけ）。
        期限をつけるとカレンダーと「やること」に出ます。100%にすると完了＝抽選から外れます。
      </div>

      {/* 🔁 毎週の項目（テンプレート） */}
      <details className="ios-row-details life-form u-mb12">
        <summary className="ios-row" style={{ padding: '6px 4px' }}>
          <span className="r-icon">🔁</span>
          <span className="r-label">毎週の項目（{recurring.length}件）</span>
          <span className="r-chevron">›</span>
        </summary>
        <div className="caption u-my6">
          毎週同じ曜日が期限のもの（授業の課題など）。週ごとに自動で下の一覧に追加されます。
        </div>
        {recurring.map((r) => (
          <div className="edit-row" key={r.id}>
            <input type="text" defaultValue={r.title} aria-label="毎週の項目の名前"
                   onBlur={(e) => { if (e.target.value !== r.title) updateRecurring(r, { title: e.target.value }) }} />
            <select value={r.weekday} aria-label={`${r.title} の期限の曜日`}
                    onChange={(e) => updateRecurring(r, { weekday: parseInt(e.target.value, 10) })}>
              {DAY_NAMES.map((dn, i) => <option key={dn} value={i}>毎週{dn}曜まで</option>)}
            </select>
            <input type="checkbox" title="有効/無効" aria-label={`${r.title} を有効にする`} checked={r.enabled}
                   onChange={(e) => updateRecurring(r, { enabled: e.target.checked })} />
            <button type="button" className="icon" aria-label={`${r.title} を削除`} onClick={async () => {
              if (!await confirmDialog(`毎週の項目「${r.title}」を削除しますか？`)) return
              act(() => api.deleteRecurringAssignment(r.id))
            }}>🗑</button>
          </div>
        ))}
        <form onSubmit={addRecurring} className="edit-row">
          <input type="text" value={recTitle} aria-label="毎週の項目名" onChange={(e) => setRecTitle(e.target.value)}
                 placeholder="毎週の項目名（例：OS 小テスト）" />
          <select value={recWd} aria-label="期限の曜日" onChange={(e) => setRecWd(parseInt(e.target.value, 10))}>
            {DAY_NAMES.map((dn, i) => <option key={dn} value={i}>毎週{dn}曜まで</option>)}
          </select>
          <button type="submit">➕ 登録</button>
        </form>
      </details>

      {/* 追加フォーム：タグ＋名前＋期限（任意）＋重点 */}
      <form onSubmit={add} className="life-form u-mb8">
        <div className="edit-row u-wrap">
          <select value={tag} onChange={(e) => setTag(e.target.value)} title="タグ" aria-label="タグ">
            {tagList.map(([c, ic]) => <option key={c} value={c}>{ic} {c}</option>)}
          </select>
          <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} aria-label="項目名"
                 style={{ flex: 1, minWidth: 180 }}
                 placeholder="項目名（例：Santa Part7長文の写経／A社のES下書き）" />
          <input type="date" value={due} onChange={(e) => setDue(e.target.value)} title="期限（任意）" aria-label="期限（任意）" />
          {due && <button type="button" className="icon" title="期限を外す" aria-label="期限を外す" onClick={() => setDue('')}>✕</button>}
          <label title="重点＝抽選で3倍出やすい">
            <input type="checkbox" checked={focus} onChange={(e) => setFocus(e.target.checked)} /> 🔥重点
          </label>
          <button type="submit">➕ 追加</button>
        </div>
      </form>

      {/* 絞り込み */}
      <div className="edit-row" style={{ marginBottom: 8, flexWrap: 'wrap' }}>
        {[['all', '🗂 すべて'], ...tagList.map(([c, ic]) => [c, `${ic} ${c}`])].map(([v, l]) => (
          <button key={v} type="button" aria-pressed={filterCat === v}
                  className={'sort-chip' + (filterCat === v ? ' on' : '')}
                  onClick={() => setFilterCat(v)}>{l}</button>
        ))}
        <label className="caption" style={{ marginLeft: 'auto' }}>
          <input type="checkbox" checked={showDone} onChange={(e) => setShowDone(e.target.checked)} /> 完了も表示
        </label>
      </div>

      <div className="ios-list">
        {visible.length === 0 && (
          <div className="ios-row ios-row-static" style={{ cursor: 'default' }}>
            <span className="r-label caption">まだありません。上のフォームから追加できます。</span>
          </div>
        )}
        {visible.map((it) => (
          <div key={it.id} className={'asg-row' + (it.done ? ' done' : '') + (it.enabled === false ? ' off' : '') + (it.notion ? ' is-notion' : '')}>
            <div className="asg-main">
              {/* Notion の項目：名前・期限・タグ・重点・メモは Notion で変える（ここでは見るだけ）。完了と「抽選」だけ変えられる */}
              <select value={it.category ?? 'その他'} title={it.notion ? 'タグ（Notion の「種類」から）' : 'タグ'} aria-label={`${it.title} のタグ`} disabled={it.notion}
                      onChange={(e) => save(it, { category: e.target.value })}>
                {tagList.map(([c, ic]) => <option key={c} value={c}>{ic}</option>)}
              </select>
              {it.recurring && <span title="毎週の項目（自動生成）">🔁</span>}
              {it.notion && <span className="asg-badge" title="Notion の「やること」から取り込んだ項目（名前・期限などは Notion で変えます）">Notion</span>}
              <input className="asg-title" type="text" defaultValue={it.title} readOnly={it.notion} aria-label="項目名"
                     onBlur={(e) => { if (!it.notion && e.target.value !== it.title) save(it, { title: e.target.value }) }} />
              {it.due_date
                ? <DueBadge daysLeft={it.days_left} dueDate={it.due_date} />
                : <span className="caption">期限なし</span>}
              {it.due_time && <span className="caption">{it.due_time}まで</span>}
              {!it.notion && (
                <input type="date" value={it.due_date || ''} title="期限（空で期限なし）" aria-label={`${it.title} の期限`}
                       onChange={(e) => save(it, { due_date: e.target.value })} />
              )}
              {!it.notion && it.due_date && (
                <button type="button" className="icon" title="期限を外す" aria-label="期限を外す" onClick={() => save(it, { due_date: '' })}>✕</button>
              )}
              <label title={it.notion ? '重点（Notion の優先度「高」）' : '重点＝抽選で3倍'}>
                <input type="checkbox" checked={!!it.focus} disabled={it.notion} onChange={(e) => save(it, { focus: e.target.checked })} /> 🔥
              </label>
              <label title="抽選に出す／出さない">
                <input type="checkbox" checked={it.enabled !== false} onChange={(e) => save(it, { enabled: e.target.checked })} /> 抽選
              </label>
              <select value={String(it.progress)} title={it.notion ? '完了にすると Notion のステータスも「完了」になります' : '進捗'} aria-label={`${it.title} の進捗`}
                      onChange={(e) => save(it, { progress: parseInt(e.target.value, 10) })}>
                {[...new Set([0, 25, 50, 75, 100, it.progress])].sort((a, b) => a - b).map((p) => (
                  <option key={p} value={p}>{p === 100 ? '✅ 完了' : `進捗 ${p}%`}</option>
                ))}
              </select>
              <button type="button" className="icon" aria-label={`${it.title} を削除`} onClick={() => remove(it)}>🗑</button>
            </div>
            <div className="asg-progress"><div style={{ width: `${it.progress}%` }} /></div>
            <details className="asg-note">
              <summary>💬 {it.notion ? '要約・所要時間（Notion）' : 'コメント'}{it.note ? '（あり）' : ''}</summary>
              <textarea defaultValue={it.note} placeholder="メモ・気づき・参考リンクなど" readOnly={it.notion} aria-label="コメント"
                        onBlur={(e) => { if (!it.notion && e.target.value !== it.note) save(it, { note: e.target.value }) }} />
            </details>
          </div>
        ))}
      </div>
    </div>
  )
}
