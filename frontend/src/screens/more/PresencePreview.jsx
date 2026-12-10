// カメラの映り方を確かめる（その他 › 在席判定。2026-11-10 依頼者の希望）
// いまのカメラの画像（本体のメモリにだけある。保存しない・PC の中からだけ・2分で自動で止まる）に、
// 見つかった顔の枠（確からしさつき）と、顔が入っていてほしい範囲（点線）を重ねて見せる。
// カメラを開くのはワーカー（webcam_worker）だけ。画面は本体の様子を約3回/秒読むだけ
import { useEffect, useRef, useState } from 'react'
import * as api from '../../api.js'
import { errorText } from '../../lib/useAsyncAction.js'
import { MINUTE_LABEL, countsText, faceBoxes, guideBox, statusTone } from '../../lib/presence.js'
import { fmtMSShort } from '../../lib/format.js'

const POLL_MS = 333   // 約3回/秒

function PresencePreview({ showToast }) {
  const [st, setSt] = useState(null)
  const [on, setOn] = useState(false)
  const [busy, setBusy] = useState(false)
  const onRef = useRef(false)
  useEffect(() => { onRef.current = on }, [on])

  // 確認中だけ本体の様子を読む（止まったら読むのをやめる）
  useEffect(() => {
    if (!on) return undefined
    let stopped = false
    let timer = null
    const tick = async () => {
      try {
        const s = await api.getPresencePreview()
        if (stopped) return
        setSt(s)
        if (!s.active) { setOn(false); return }
      } catch { /* 次の読み込みで直る */ }
      if (!stopped) timer = setTimeout(tick, POLL_MS)
    }
    tick()
    return () => { stopped = true; clearTimeout(timer) }
  }, [on])

  // 画面を閉じたら止める（カメラの画像をメモリからも消す）
  useEffect(() => () => {
    if (onRef.current) api.stopPresencePreview().catch(() => {})
  }, [])

  const start = async () => {
    setBusy(true)
    try {
      setSt(await api.startPresencePreview())
      setOn(true)
    } catch (e) { showToast?.(errorText(e)) } finally { setBusy(false) }
  }
  const stop = async () => {
    setOn(false)
    setSt(null)
    try { await api.stopPresencePreview() } catch { /* 2分で自動で止まる */ }
  }

  const status = st?.status ?? { code: 'starting', label: 'カメラを準備しています…', hint: '' }
  const th = st?.thresholds ?? {}
  const boxes = faceBoxes(st?.faces, th.score)
  const guide = guideBox(st?.guide)
  const best = boxes.reduce((a, b) => (a == null || b.score > a.score ? b : a), null)
  const ratio = st?.width && st?.height ? `${st.width} / ${st.height}` : '4 / 3'

  return (
    <div className="ios-widget">
      <div className="w-label">カメラの映り方を確かめる</div>
      {!on ? (
        <>
          <div className="caption">
            いまのカメラの画像に、見つかった顔の枠と、顔が入っていてほしい範囲（点線）を重ねて見せます。
            画像は保存せず、この PC の中だけで表示し、2分たつか、この画面を閉じると止まります。
          </div>
          <div className="edit-row u-mt8">
            <button type="button" className="primary" disabled={busy} onClick={start}>カメラの映り方を確かめる</button>
          </div>
        </>
      ) : (
        <>
          <div className="pv-frame" style={{ aspectRatio: ratio }}>
            {st?.has_frame
              ? <img className="pv-img" src={api.presencePreviewImageUrl(st.seq)} alt="いまのカメラの映像（左右反転）" />
              : <div className="pv-wait caption">{status.label}</div>}
            {guide && (
              <div className="pv-guide" style={{ left: `${guide.left}%`, top: `${guide.top}%`, width: `${guide.width}%`, height: `${guide.height}%` }}>
                <span className="pv-guide-label">顔をこの中に</span>
              </div>
            )}
            {boxes.map((b, i) => (
              <div key={i} className={'pv-face' + (b.ok ? ' ok' : ' weak')}
                   style={{ left: `${b.left}%`, top: `${b.top}%`, width: `${b.width}%`, height: `${b.height}%` }}>
                <span className="pv-face-label">{b.score.toFixed(2)}</span>
              </div>
            ))}
          </div>
          <div className={'pv-status ' + statusTone(status.code)} role="status">{status.label}</div>
          {status.hint && <div className="caption">{status.hint}</div>}
          {best?.cutTop && <div className="caption pv-warn">顔の枠が画像の上の端に付いています。顔の上半分が映っていない可能性があります（カメラを少し下に向けてください）。</div>}
          <div className="pv-meta">
            <span>明るさ {st?.brightness != null ? `${Math.round(st.brightness)}/255` : '-'}（暗さの基準 {th.dark ?? '-'}）</span>
            <span>顔の確からしさ {best ? best.score.toFixed(2) : '-'}（基準 {th.score != null ? Number(th.score).toFixed(2) : '-'}）</span>
            <span>検出 {st?.detector === 'yunet' ? 'YuNet' : st?.detector === 'haar' ? 'Haar（予備）' : '-'}</span>
            <span>残り {fmtMSShort(st?.remaining_sec)}</span>
          </div>
          <div className="caption">鏡のように左右を反転して表示しています。枠が緑なら在席と判定でき、オレンジは確からしさが基準に届いていません。</div>
          <div className="w-label u-mt10">今日の判定（1分ごと）</div>
          <div className="caption">{countsText(st?.today?.counts)}</div>
          {(st?.today?.recent ?? []).length > 0 && (
            <div className="pv-minutes" aria-label="最近30分の判定">
              {st.today.recent.map((m) => (
                <span key={m.minute} className={'pv-min s-' + m.state} title={`${m.minute} ${MINUTE_LABEL[m.state] ?? m.state}`} />
              ))}
            </div>
          )}
          <div className="edit-row u-mt8">
            <button type="button" onClick={stop}>やめる</button>
            <button type="button" className="small" disabled={busy} onClick={start}>2分延長</button>
          </div>
        </>
      )}
    </div>
  )
}

export default PresencePreview
