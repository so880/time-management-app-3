// シートのやることを完了にする確認のシート（ホーム・その他 › やること）。2026-12-03 第2段階
// - 実際(分)の初期値：シートのやった時間＋一度も送っていない数えた分（本体の complete_preview）。
//   足せたか分からない分は入れない（その他 › やること の「答えが要るもの」で答える）。計測中のやることは押せない
// - 振り返りはなくてもよい。「完了にする」で本体の送信待ちに入れて送る（送れなくても消えない。二度押しは already）
// - 押したらすぐ閉じる（2026-12-04）。行はすぐ「済み」になり、シートへは本体が裏で送る（useSheet の complete）。
//   本体に断られたら（計測中・送る途中の時間など）入れた値のまま開き直す（target.draft）
// - アプリで計測した時間（数えた分・計測した分）を並べて見せる（決定 4：シートには数えた分、アプリでは両方）
import { useEffect, useState } from 'react'
import * as api from '../../api.js'
import { Note, Pill, SoftSheet } from './parts.jsx'

const MINUTES_MAX = 10000   // 本体の sheet_sync.MINUTES_MAX と同じ
const REVIEW_MAX = 500      // 本体の sheet_sync.REVIEW_MAX と同じ

function CompleteForm({ target, onClose, onSubmit }) {
  const [preview, setPreview] = useState(null)
  const [minutes, setMinutes] = useState(target.draft?.minutes == null ? '' : String(target.draft.minutes))
  const [review, setReview] = useState(target.draft?.review ?? '')
  useEffect(() => {
    let alive = true
    api.getSheetCompletePreview(target.id).then((p) => {
      if (!alive) return
      setPreview(p)
      setMinutes((m) => (m === '' ? String(p.minutes ?? 0) : m))
    }).catch(() => { if (alive) setPreview({ failed: true }) })
    return () => { alive = false }
  }, [target.id])

  const n = minutes.trim() === '' ? null : Number(minutes)
  const bad = n !== null && (!Number.isInteger(n) || n < 0 || n > MINUTES_MAX)
  const submit = () => onSubmit({ id: target.id, name: target.name }, n, review.trim())
  return (
    <div className="shc">
      <p className="shc-name">{preview?.name || target.name || target.id}</p>
      <label className="shc-field">
        <span>実際(分)</span>
        <input type="number" inputMode="numeric" min="0" max={MINUTES_MAX} value={minutes}
               onChange={(e) => setMinutes(e.target.value)} aria-invalid={bad || undefined} />
      </label>
      {preview && !preview.failed && (
        <Note>
          シートのやった時間 {preview.done_min}分{preview.unsent_min > 0 ? `＋まだ送っていない数えた分 ${preview.unsent_min}分` : ''}。
          アプリで計測：数えた {preview.app_credited}分（計測 {preview.app_measured}分）{preview.estimate != null ? `・目安 ${preview.estimate}分` : ''}
        </Note>
      )}
      {preview?.measuring && <Note className="shc-err">計測中です。タイマーを止めてから完了にしてください</Note>}
      {preview?.in_flight_min > 0 && (
        <Note className="shc-err">シートへ送る途中の時間（{preview.in_flight_min}分）があります。つながってから完了にしてください</Note>
      )}
      {preview?.unknown_min > 0 && (
        <Note>シートに入ったか分からない時間 {preview.unknown_min}分は含めていません（その他 › やること の「答えが要るもの」で答えます）</Note>
      )}
      {preview?.failed && <Note>いまの時間を読めませんでした。空のままなら、送る途中の時間を先に送ってからシートのやった時間を使います</Note>}
      {bad && <Note className="shc-err">0〜{MINUTES_MAX} の整数にしてください</Note>}
      <label className="shc-field is-col">
        <span>振り返り（なくてもよい）</span>
        <textarea rows={3} maxLength={REVIEW_MAX} value={review} onChange={(e) => setReview(e.target.value)}
                  placeholder="かかった理由・次に気をつけること" />
      </label>
      <div className="shc-acts">
        <Pill tone="text" data-ux="sheet.complete-cancel" onClick={onClose}>やめる</Pill>
        <Pill tone="solid" data-ux="sheet.complete-submit" onClick={submit} disabled={bad || !!preview?.measuring || preview?.in_flight_min > 0}>完了にする</Pill>
      </div>
      <Note>シートの行を「完了」にして、完了のタブへ移します。解除の条件には入りません</Note>
    </div>
  )
}

export default function SheetComplete({ target, onClose, onSubmit }) {
  return (
    <SoftSheet open={!!target} onClose={onClose} title="シートのやることを完了にする">
      {target && <CompleteForm key={target.id} target={target} onClose={onClose} onSubmit={onSubmit} />}
    </SoftSheet>
  )
}
