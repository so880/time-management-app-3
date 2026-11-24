// 確認のシート（lib/confirm.js の confirmDialog が開く）。App.jsx に 1 つだけ置く
// 見た目はほかのシートと同じ（SoftSheet）。押したボタンの位置から開き、Esc・背景・下へ引っぱると「いいえ」
import { useRef } from 'react'
import { answerConfirm, useConfirmRequest } from '../lib/confirm.js'
import { Pill, SoftSheet } from '../screens/shared/parts.jsx'

export default function ConfirmHost() {
  const req = useConfirmRequest()
  const originRef = useRef(null)
  originRef.current = req?.origin ?? null
  return (
    <SoftSheet open={!!req} onClose={() => answerConfirm(false)} originRef={originRef} title="確認">
      {req && (
        <div className="confirm-body">
          <p className="confirm-msg">{req.message}</p>
          <div className="confirm-acts">
            <Pill tone="text" onClick={() => answerConfirm(false)}>キャンセル</Pill>
            <Pill tone={req.danger ? 'danger' : 'solid'} onClick={() => answerConfirm(true)}>{req.ok}</Pill>
          </div>
        </div>
      )}
    </SoftSheet>
  )
}
