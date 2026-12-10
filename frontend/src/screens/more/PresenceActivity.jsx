// 📷 勉強ではない状態の判定（2026-11-11 依頼者の承認）：小窓のタイマーの間だけ、カメラの数値から
// 「明らかにスマホを触っている」「大きくリクライニングしている」を判定する。迷うときは勉強として数える。画像は保存しない。
// 段階：評価（ラベルを選んで数値を記録）→ 記録だけ（判定を記録し、小窓で答えを聞く）→ 本番（本人が押したときだけ）
import { useCallback, useEffect, useState } from 'react'
import { useAlive } from '../../lib/useAlive.js'
import * as api from '../../api.js'
import { usePolling } from '../../lib/usePolling.js'
import { errorText } from '../../lib/useAsyncAction.js'
import { confirmDialog } from '../../lib/confirm.js'
import {
  STAGES, VERDICT_COLS, accuracyText, elapsedText, eventText, falseText, foundText, matrixRows, stageActions,
  thresholdText,
} from '../../lib/activity.js'

const EVAL_BEAT_MS = 2000   // 評価のラベルを本体へ送る間隔（画面を閉じると本体は15秒で止める）

function MatrixTable({ report }) {
  const rows = matrixRows(report)
  return (
    <table className="act-matrix">
      <thead>
        <tr><th>ラベル＼判定</th>{VERDICT_COLS.map((c) => <th key={c.key}>{c.name}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.key}>
            <th>{r.name}</th>
            {r.cells.map((c) => (
              <td key={c.key} className={c.bad ? 'bad' : c.hit && c.n ? 'hit' : ''}>{c.n}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function PresenceActivity({ showToast }) {
  const [st, setSt] = useState(null)
  const [report, setReport] = useState(null)
  const [sug, setSug] = useState(null)
  const [label, setLabel] = useState('')
  const [busy, setBusy] = useState(false)
  const alive = useAlive()

  const load = useCallback(async () => {
    try {
      const [s, r] = await Promise.all([api.getActivityState(), api.getActivityReport()])
      if (!alive.current) return
      setSt(s); setReport(r)
    } catch { /* 次の読み込みで直る */ }
  }, [alive])
  usePolling(load, 15000, [load])

  // 評価：ラベルを選んでいる間、2秒ごとに本体へ送る（画面を離れたら止める）
  useEffect(() => {
    if (!label) return undefined
    let stop = false
    const beat = async () => {
      try {
        const r = await api.setActivityEval(label)
        if (!stop && alive.current) setSt((s) => (s ? { ...s, eval: r.eval, today: r.today } : s))
      } catch (e) { if (!stop && alive.current) showToast?.(errorText(e)) }
    }
    beat()
    const t = setInterval(beat, EVAL_BEAT_MS)
    return () => {
      stop = true
      clearInterval(t)
      api.setActivityEval('').catch(() => { /* 本体が15秒で止める */ })
    }
  }, [label, showToast, alive])

  const act = async (fn, done) => {
    setBusy(true)
    try { await done(await fn()) } catch (e) { showToast?.(errorText(e)) } finally { if (alive.current) setBusy(false) }
  }
  const changeStage = async (a) => {
    if (a.confirm && !(await confirmDialog(a.confirm))) return
    act(() => api.setActivityStage(a.to), async (r) => {
      showToast?.(r.pending ? `明日（${r.stage.since}）から「${STAGES.find((s) => s.key === a.to)?.name}」になります` : `「${r.stage.stage_label}」にしました`)
      setSt(r)
    })
  }
  const makeSuggestion = () => act(api.suggestActivity, async (r) => { setSug(r) })
  const applySuggestion = () => act(api.applyActivitySuggestion, async (r) => {
    showToast?.(r.pending ? '甘くする変更は明日から有効になります' : 'しきい値の案を当てはめました')
    setSt(r)
    setSug(null)
    await load()
  })

  if (!st) return <div className="ios-widget"><div className="caption">読み込み中…</div></div>
  const stage = st.stage?.stage ?? 'eval'
  const th = st.thresholds ?? {}
  const counts = st.today?.label ?? {}
  const evalSince = st.eval?.since ? Math.max(0, Date.now() / 1000 - st.eval.since) : 0

  return (
    <div className="ios-widget act-page">
      <div className="w-label">勉強ではない状態の判定</div>
      <div className="caption">
        小窓のタイマーが動いている間だけ、カメラの数値から「明らかにスマホを触っている」「大きくリクライニングしている（深くもたれた姿勢）」を判定します。
        スマホは「スマホらしい物・手と重なる・下を向いている・キーボードとマウスの操作がない」がそろったときだけ（1分のうち{Math.round((st.rules?.phone_ratio ?? 0.7) * 100)}%以上）、
        リクライニングは{st.rules?.recline_run_min ?? 3}分以上続いたときだけです。迷うとき・ノートを見て下を向く・考え事は勉強として数えます。画像は保存しません。
      </div>

      <ol className="act-stages">
        {STAGES.map((s) => (
          <li key={s.key} className={s.key === stage ? 'now' : ''}>
            <strong>{s.name}</strong><span className="caption">{s.text}</span>
          </li>
        ))}
      </ol>
      {st.stage?.pending && <div className="caption">{st.stage.since} から「{STAGES.find((s) => s.key === st.stage.pending)?.name}」になります</div>}
      <div className="edit-row u-mt8">
        {stageActions(stage, !!th.baseline).map((a) => (
          <button type="button" className="small" key={a.to} disabled={busy || a.disabled} onClick={() => changeStage(a)}>{a.label}</button>
        ))}
        {stage === 'eval' && !th.baseline && <span className="caption">評価をして、しきい値の案を当てはめると「記録だけ」にできます</span>}
      </div>

      <div className="act-section">
        <div className="lock-row"><strong>評価（ラベルを選ぶ）</strong>
          {label && <span className="caption">記録中：{st.labels.find((l) => l.key === label)?.name}（{elapsedText(evalSince)}）</span>}
        </div>
        <div className="caption">いまの状態を選ぶと、その間の約2秒ごとの数値とラベルだけを記録します（タイマーは要りません）。1つにつき数分ずつ記録してください。</div>
        <div className="act-labels">
          {st.labels.map((l) => (
            <button type="button" key={l.key} className={'small act-label' + (label === l.key ? ' on' : '')}
                    onClick={() => setLabel(label === l.key ? '' : l.key)}>
              {l.name}<span className="act-count">{counts[l.key] ?? 0}</span>
            </button>
          ))}
          {label && <button type="button" className="small" onClick={() => setLabel('')}>止める</button>}
        </div>
        <div className="caption">数字は今日のサンプルの数（2秒に1つ）。画面で勉強・ノート・考え事は「勉強」として数えるべきもの（誤検知を数える側）です。</div>
      </div>

      {report && (
        <div className="act-section">
          <div className="lock-row"><strong>評価の結果（1分単位）</strong><span className="caption">いまのしきい値で判定した場合</span></div>
          <MatrixTable report={report} />
          <div className="caption">{falseText(report.summary)}</div>
          <div className="caption">{foundText(report.summary)}</div>
        </div>
      )}

      <div className="act-section">
        <div className="lock-row"><strong>しきい値</strong>
          <button type="button" className="small" disabled={busy} onClick={makeSuggestion}>しきい値の案を出す</button>
        </div>
        <div className="caption">いま：{th.baseline ? thresholdText(th) : 'まだありません（評価のあとで案を当てはめます）'}</div>
        {th.pending && <div className="caption">{th.since} から：{thresholdText(th.pending)}</div>}
        {sug && (
          <div className="act-sug u-mt8">
            {sug.ok ? (
              <>
                <div className="caption">案：{thresholdText(sug.thresholds)}</div>
                <MatrixTable report={{ labels: report?.labels ?? st.labels, matrix: sug.matrix }} />
                <div className="caption">{falseText(sug.summary)}</div>
                <div className="caption">{foundText(sug.summary)}</div>
                <div className="caption">案は「勉強のラベルを1分も勉強ではないとしない」値のうち、さらに1段階判定が出やすくしても誤検知が出ないものです。</div>
              </>
            ) : <div className="caption">案を出せません</div>}
            {(sug.notes ?? []).map((n) => <div key={n} className="caption pv-warn">{n}</div>)}
            {sug.ok && (
              <div className="edit-row u-mt8">
                <button type="button" className="small" disabled={busy || (sug.summary?.study_false ?? 0) > 0} onClick={applySuggestion}>この案を当てはめる</button>
                {stage === 'on' && <span className="caption">本番の日に甘くする変更は、制限中はできず明日から有効です</span>}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="act-section">
        <strong>判定の記録</strong>
        <div className="caption">{accuracyText(st.accuracy)}</div>
        {(st.events ?? []).length === 0
          ? <div className="caption">まだ判定はありません</div>
          : <ul className="act-events">{st.events.slice(0, 8).map((e) => <li key={e.id + e.kind}>{eventText(e)}</li>)}</ul>}
        <div className="caption">「いいえ」の答えは記録して、しきい値の見直しに使うだけです（本番の判定は取り消せません）。
          数値は{st.rules?.keep_days ?? 14}日、評価のラベルの付いた数値は{st.rules?.keep_labeled_days ?? 180}日残します。</div>
      </div>
    </div>
  )
}

export default PresenceActivity
