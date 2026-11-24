// 在席判定の調整（10分の案内つき。2026-11-10 依頼者の決定）
// 座る3分 → 手元を見る2分 → 画面の端を見る2分 → 席を離れる2分 → カバーを閉じる1分。
// 本体は顔の確からしさと明るさだけを残し、基準の案を出す。当てはめるのは本人（甘くする変更は制限中は不可・翌日から）
import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../../api.js'
import { errorText } from '../../lib/useAsyncAction.js'
import { mmss } from '../../lib/presence.js'

const PHASE_NAME = { sit: '座る', notes: '手元を見る', edges: '画面の端を見る', leave: '席を離れる', cover: 'カバーを閉じる' }

function PresenceCalibration({ showToast, onApplied }) {
  const [cal, setCal] = useState(null)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try { setCal(await api.getPresenceCalibration()) } catch { /* 次の読み込みで直る */ }
  }, [])
  useEffect(() => { load() }, [load])

  // 調整中は1秒ごとに読み、終わったら結果を保存して案を見せる
  const active = !!cal?.active
  const finished = !!cal?.current?.finished
  useEffect(() => {
    if (!active) return undefined
    const t = setInterval(load, 1000)
    return () => clearInterval(t)
  }, [active, load])
  const finishing = useRef(false)   // 終わった調整の保存を1回だけ送る
  useEffect(() => {
    if (!finished || finishing.current) return
    finishing.current = true
    ;(async () => {
      try {
        const r = await api.finishPresenceCalibration()
        setResult(r.result)
        setCal(r)
        if (r.mode?.mode_label) showToast?.(`調整を終えました。${r.mode.mode_label}`)
        onApplied?.()   // 上の「数え方」（試運転中・本番）を読み直す
      } catch (e) { showToast?.(errorText(e)) } finally { finishing.current = false }
    })()
  }, [finished, showToast, onApplied])

  const act = async (fn) => {
    setBusy(true)
    try { setCal(await fn()) } catch (e) { showToast?.(errorText(e)) } finally { setBusy(false) }
  }
  const apply = async (sug) => {
    setBusy(true)
    try {
      const r = await api.setPresenceThresholds({ score: sug.score, dark: sug.dark })
      showToast?.(r.pending ? '基準を甘くする変更は、明日から有効になります' : '基準を当てはめました')
      onApplied?.()
      await load()
    } catch (e) { showToast?.(errorText(e)) } finally { setBusy(false) }
  }

  const th = cal?.thresholds ?? {}
  const sug = result ?? cal?.saved?.suggestion ?? null
  const phase = cal?.phase

  return (
    <div className="ios-widget">
      <div className="w-label">調整（10分）</div>
      <div className="lock-row">
        <span>いまの基準</span>
        <span className="caption">
          顔の確からしさ {th.score != null ? Number(th.score).toFixed(2) : '-'}・暗さ {th.dark ?? '-'}
          {(th.score_pending != null || th.dark_pending != null) &&
            `（${th.since} から ${th.score_pending != null ? `確からしさ ${Number(th.score_pending).toFixed(2)}` : ''}${th.dark_pending != null ? ` 暗さ ${th.dark_pending}` : ''}）`}
        </span>
      </div>
      {active && phase ? (
        <div className="cal-run">
          <div className="caption">{phase.index + 1}／{cal.phases.length}：{PHASE_NAME[phase.name] ?? phase.name}（あと {mmss(phase.phase_remaining_sec)}）</div>
          <div className="cal-guide">{phase.guide}</div>
          <ol className="cal-steps">
            {cal.phases.map((p, i) => (
              <li key={p.name} className={i < phase.index ? 'done' : i === phase.index ? 'now' : ''}>
                {PHASE_NAME[p.name] ?? p.name} {p.minutes}分
              </li>
            ))}
          </ol>
          <div className="caption">全体の残り {mmss(phase.remaining_sec)}。画像は保存しません（確からしさと明るさだけを使います）。</div>
          <div className="edit-row u-mt8">
            <button type="button" disabled={busy} onClick={() => act(api.stopPresenceCalibration)}>やめる</button>
          </div>
        </div>
      ) : (
        <>
          <div className="caption">
            画面の案内に合わせて、座る（3分）・手元を見る（2分）・画面の端を見る（2分）・席を離れる（2分）・カバーを閉じる（1分）を行うと、
            この部屋とカメラに合った基準の案を出します。調整を終えた翌日から、在席判定を数え方に使います（本番）。当てはめるかどうかは自分で決めます（甘くする変更は制限中はできず、明日から有効）。
          </div>
          <div className="edit-row u-mt8">
            <button type="button" disabled={busy || finished} onClick={() => act(api.startPresenceCalibration)}>調整を始める</button>
          </div>
        </>
      )}
      {sug && !active && (
        <div className="cal-result u-mt10">
          <div className="lock-row">
            <span>案：顔の確からしさ {Number(sug.score).toFixed(2)}・暗さ {sug.dark}</span>
            <button type="button" className="small" disabled={busy} onClick={() => apply(sug)}>この基準を当てはめる</button>
          </div>
          <div className="caption">
            案の基準で顔ありになった割合：{Object.entries(sug.rates ?? {}).map(([k, v]) => `${PHASE_NAME[k] ?? k} ${v == null ? '-' : Math.round(v * 100) + '%'}`).join('・')}
          </div>
          {(sug.notes ?? []).map((n) => <div key={n} className="caption pv-warn">{n}</div>)}
          {cal?.saved?.at && !result && <div className="caption">前回の調整：{cal.saved.at}</div>}
          {cal?.mode?.mode_label && <div className="caption">{cal.mode.mode_label}</div>}
        </div>
      )}
    </div>
  )
}

export default PresenceCalibration
