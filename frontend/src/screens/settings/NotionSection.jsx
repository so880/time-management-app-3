// 設定 › Notion 連携
// - トークン（内部インテグレーションのシークレット）は本体の SQLite にだけ保存。画面には返らない（保存済みかだけ分かる）
// - トークンを保存すると、インテグレーションに共有されたデータベースの一覧を出し、「やること」「予定」を選ぶ。
//   選べるのは列の形が合うもの（本体の fits）だけ。合うものがちょうど1つなら最初から選ぶ。同じものを2つには選べない
//   （2026-11-09：「予定」を「やること」にも選んで、名前のない項目が入った事故の再発防止。本体でも保存・取り込みのたびに確かめる）
// - 最後に取り込めた時刻・エラー、初回の「同じものか」の確認、完了の書き戻しの状況を出す
import { useCallback, useEffect, useState } from 'react'
import * as api from '../../api.js'
import { useAsyncAction } from '../../lib/useAsyncAction.js'

export default function NotionSection({ showToast }) {
  const [st, setSt] = useState(null)
  const [token, setToken] = useState('')
  const [dbs, setDbs] = useState(null)        // [{id, title, fits: 'tasks' | 'events' | null}]
  const [tasksDs, setTasksDs] = useState('')
  const [eventsDs, setEventsDs] = useState('')
  const [runAction, busy] = useAsyncAction(showToast)

  const apply = useCallback((s) => {
    setSt(s)
    setTasksDs(s.tasks_ds || '')
    setEventsDs(s.events_ds || '')
  }, [])
  const refresh = useCallback(() => api.getNotionStatus().then(apply).catch(() => {}), [apply])
  useEffect(() => { refresh() }, [refresh])

  // 操作 1 回：本体の返事を待ってから知らせる。失敗は「⚠️ 理由」で null を返す
  const run = async (fn, okMsg) => {
    const r = await runAction(fn, okMsg)
    return r.ok ? r.value : null
  }

  const loadDbs = async (prefill) => {
    const r = await run(() => api.getNotionDatabases())
    if (!r) return
    setDbs(r.databases)
    // 形の合わないものは選んだままにしない（合うものがちょうど1つなら、空のところにそれを入れる）
    const pick = (cur, slot, guess) => {
      if (cur && r.databases.some((d) => d.id === cur && d.fits === slot)) return cur
      return prefill ? (guess || '') : ''
    }
    setTasksDs((cur) => pick(cur, 'tasks', r.guess.tasks_ds))
    setEventsDs((cur) => pick(cur, 'events', r.guess.events_ds))
  }

  const saveToken = async () => {
    if (!token.trim()) return
    const s = await run(() => api.setNotionConfig({ token: token.trim() }), 'トークンを保存しました 💾')
    if (!s) return
    setToken('')
    apply(s)
    loadDbs(true)
  }

  const saveDbs = async () => {
    const s = await run(() => api.setNotionConfig({ tasks_ds: tasksDs, events_ds: eventsDs }), '読むデータベースを保存しました 💾')
    if (s) apply(s)
  }

  const syncNow = async () => {
    const r = await run(() => api.syncNotion())
    if (r) showToast(`取り込みました（やること ${r.tasks}件・予定 ${r.events}件）`)
    refresh()
  }

  const link = async (pageId, asgId) => {
    const s = await run(() => api.linkNotionPage(pageId, asgId), asgId == null ? '別のものとして、次の取り込みで入れます' : '次の取り込みでつなぎます')
    if (s) apply(s)
  }

  if (!st) return <div className="caption">読み込み中…</div>
  const status = st.status || {}
  return (
    <div className="notion-set">
      <div className="caption u-mb8">
        Notion の「やること」をルーレット項目に、「予定」を今日・カレンダーの予定に取り込みます。取り込むのは 1 日 1 回、その日はじめてアプリを開いたときです（すぐ取り込みたいときは「今すぐ取り込む」）。
        アプリで完了にした「やること」は、Notion のステータスも「完了」にします（それ以外は Notion に書きません）。
        Notion の予定は解除・特例・習慣の判定には使いません。
      </div>

      <div className="edit-row">
        <input type="password" value={token} autoComplete="new-password" style={{ flex: 1, minWidth: 200 }}
               placeholder={st.token_set ? '保存済み（変えるときだけ入力）' : 'インテグレーションのシークレット（ntn_…）'}
               onChange={(e) => setToken(e.target.value)} />
        <button type="button" className="small" disabled={busy || !token.trim()} onClick={saveToken}>💾 保存</button>
      </div>
      {st.token_set && <div className="caption">✅ トークンは保存済みです（中身はこの画面に出しません）</div>}

      {st.token_set && (
        <>
          <div className="caption u-mt10">読むデータベース</div>
          {!dbs && <button type="button" className="small" disabled={busy} onClick={() => loadDbs(true)}>📚 データベースの一覧を読む</button>}
          {dbs && (
            <>
              {[['tasks', 'やること', tasksDs, setTasksDs, eventsDs], ['events', '予定', eventsDs, setEventsDs, tasksDs]].map(([slot, label, val, set, other]) => {
                const options = dbs.filter((d) => d.fits === slot && d.id !== other)
                return (
                  <div key={slot}>
                    <div className="edit-row">
                      <span style={{ minWidth: 64 }}>{label}</span>
                      <select value={val} onChange={(e) => set(e.target.value)} aria-label={`${label}のデータベース`}>
                        <option value="">（読まない）</option>
                        {options.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
                      </select>
                    </div>
                    {options.length === 0 && (
                      <div className="caption notion-err">
                        {slot === 'tasks'
                          ? '『やること』のデータベースがアプリから見えていません。Notion で『やること』を開き、右上の『…』→『接続』で Focus & Cafe を許可してから『一覧を読み直す』を押してください'
                          : '『予定』のデータベースがアプリから見えていません。Notion で『予定』を開き、右上の『…』→『接続』で Focus & Cafe を許可してから『一覧を読み直す』を押してください'}
                      </div>
                    )}
                  </div>
                )
              })}
              <div className="edit-row">
                <button type="button" className="small" disabled={busy || (!!tasksDs && tasksDs === eventsDs)} onClick={saveDbs}>💾 この2つを使う</button>
                <button type="button" className="small" disabled={busy} onClick={() => loadDbs(true)}>🔄 一覧を読み直す</button>
              </div>
            </>
          )}
          {!dbs && (st.tasks_ds || st.events_ds) && (
            <div className="caption">
              やること：{st.tasks_ds ? '選択済み' : '読まない'}／予定：{st.events_ds ? '選択済み' : '読まない'}（変えるときは一覧を読んで選び直します）
            </div>
          )}

          <div className="edit-row u-mt10">
            <button type="button" className="small" disabled={busy || !(st.tasks_ds || st.events_ds)} onClick={syncNow}>🔄 今すぐ取り込む</button>
          </div>
          <div className="caption">
            最後に取り込めた時刻：{status.last_success || 'まだありません'}
            {status.last_success && `（やること ${status.tasks ?? 0}件・予定 ${status.events ?? 0}件）`}
          </div>
          {status.error && (
            <div className="caption notion-err">⚠️ {status.last_try} の取り込みに失敗：{status.error}（前のデータのまま表示しています）</div>
          )}
          {st.missing > 0 && <div className="caption">Notion で消えた項目 {st.missing}件は抽選から外しました（ルーレット項目の一覧で削除できます）。</div>}

          {st.candidates.length > 0 && (
            <div className="u-mt10">
              <div className="caption"><strong>同じものですか？</strong>（Notion の「やること」と、アプリで作った未完了の項目の名前が似ています。答えるまでその「やること」は取り込みません）</div>
              {st.candidates.map((c) => (
                <div key={c.page_id} className="notion-cand">
                  <div>Notion：<strong>{c.title}</strong></div>
                  {c.matches.map((m) => (
                    <div className="edit-row" key={m.id}>
                      <span className="u-flex1">アプリ：{m.title}</span>
                      <button type="button" className="small" disabled={busy} onClick={() => link(c.page_id, m.id)}>同じものとしてつなぐ</button>
                    </div>
                  ))}
                  <button type="button" className="small" disabled={busy} onClick={() => link(c.page_id, null)}>別のまま（新しく取り込む）</button>
                </div>
              ))}
            </div>
          )}

          {(st.writeback_queue.length > 0 || st.writeback_log.length > 0) && (
            <div className="u-mt10">
              <div className="caption">Notion への完了の書き戻し</div>
              {st.writeback_queue.map((q, i) => (
                <div key={'q' + i} className="caption">⏳ {q.title}（送信待ち{q.tries ? `・${q.tries}回失敗：${q.error}` : ''}）</div>
              ))}
              {st.writeback_log.map((l, i) => (
                <div key={'l' + i} className={'caption' + (l.ok ? '' : ' notion-err')}>{l.ok ? '✅' : '⚠️'} {l.at} {l.title}{l.ok ? '' : `：${l.error}`}</div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  )
}
