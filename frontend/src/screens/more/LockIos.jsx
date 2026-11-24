// 🔐 制限タブ：いまの制限状態・解除申請（AI審査）・申請履歴・面接などの特例・ブロック記録
// 解除は本人の一存ではできない。理由（何時から何時まで・何のため）を書いて申請し、AI の審査官が
// 「事実かつ必要」と判断したときだけ、その時間帯だけ解除される（gate_api.request_unlock）。
import { useEffect, useState } from 'react'
import * as api from '../../api.js'
import { EXEMPT_RULES_FALLBACK } from '../../lib/constants.js'
import { addDays, hmOf, ymd } from '../../lib/format.js'
import { refreshGateStatus, useGateStatus, usePolicy } from '../../lib/sharedPoll.js'
import { usePolling } from '../../lib/usePolling.js'
import { errorText, useAsyncAction } from '../../lib/useAsyncAction.js'
import { confirmDialog } from '../../lib/confirm.js'

// いまから offsetMin 分後の "HH:MM"
const nowHM = (offsetMin = 0) => hmOf(Date.now() + offsetMin * 60000)

const EX_STATUS = { pending: '⏳ 審査待ち', approved: '✔ 承認', rejected: '✖ 却下', cancelled: '－ 取り下げ' }

// 💼 面接などの特例（AI 審査）：24時間以上前に申請 → Claude が審査 → 承認なら前後60分を全解除＋カメラ停止
function ExemptionSection({ showToast }) {
  const [data, setData] = useState(null)
  const [form, setForm] = useState({ date: ymd(addDays(new Date(), 2)), start: '14:00', end: '15:00', company: '', kind: '面接', evidence: '' })
  const [run, busy] = useAsyncAction(showToast)   // 送信中は 2 回目を受け付けない
  const [err, setErr] = useState('')
  const load = async () => { try { setData(await api.getExemptions()) } catch { /* 表示だけ */ } }
  useEffect(() => { load() }, [])
  const policy = usePolicy()
  // 申請の決まり：/api/gate/exemptions の rules → 読めなければ予備の値（種類と余白は /api/policy）
  const rules = data?.rules ?? { ...EXEMPT_RULES_FALLBACK, kinds: policy.exempt_kinds, margin_min: policy.exempt_margin_min }
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }))
  // 失敗はトーストではなく欄の下に理由を出す（審査の決まりに合わない理由を読めるように）
  const submit = () => run(async () => {
    setErr('')
    try {
      await api.requestExemption(form)
    } catch (e) { setErr(e?.message ?? '送信できませんでした'); return }
    showToast?.('申請しました。AI の審査後に反映されます')
    setForm((f) => ({ ...f, company: '', evidence: '' }))
    await load()
  })
  return (
    <div className="ios-widget u-mb12">
      <div className="w-label">面接などの特例を申請する（AI 審査）</div>
      <div className="caption">
        面接・面談・選考などは、<strong>開始の{rules.min_lead_hours}時間以上前</strong>に登録してください。Claude が「実在の企業の具体的な選考で、根拠がある」と判断したものだけ承認され、
        承認された時間帯の<strong>前後{rules.margin_min}分</strong>はすべての制限を外し、全画面ロックも出さず、カメラも止めます。
        1件{rules.max_minutes}分以内・週{rules.week_cap}件まで。「準備したい」「念のため」は却下されます。当日の用事は上の「解除を申請する」へ。
      </div>
      <div className="edit-row u-mt8">
        <input type="date" value={form.date} onChange={set('date')} />
        <input type="time" value={form.start} onChange={set('start')} />
        <span className="caption">〜</span>
        <input type="time" value={form.end} onChange={set('end')} />
        <select value={form.kind} onChange={set('kind')}>
          {(rules.kinds ?? []).map((k) => <option key={k} value={k}>{k}</option>)}
        </select>
      </div>
      <div className="edit-row">
        <input type="text" value={form.company} onChange={set('company')} placeholder="会社・団体名（正式名称）" className="u-flex1" />
      </div>
      <div className="edit-row">
        <input type="text" value={form.evidence} onChange={set('evidence')} placeholder="根拠：案内メールの件名・予約ページ・担当者名など" className="u-flex1" />
        <button type="button" className="primary" disabled={busy || form.company.trim().length < 2 || form.evidence.trim().length < 5}
                onClick={submit}>{busy ? '送信中…' : '申請する'}</button>
      </div>
      {err && <div className="info-box warn u-mt6">{err}</div>}
      {(data?.today ?? []).length > 0 && (
        <div className="info-box u-mt8">
          💼 今日の特例（承認済み）：{data.today.map((w) => `${w.start}〜${w.end} ${w.title}`).join('／')}
        </div>
      )}
      {(data?.requests ?? []).length > 0 && (
        <div className="u-mt8">
          {data.requests.slice(0, 10).map((r) => (
            <div key={r.id} className="lock-log-r" style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
              <span>{EX_STATUS[r.status] ?? r.status}{r.over_cap ? '（週の上限超え・無効）' : ''}</span>
              <span>{r.date} {r.start}〜{r.end}　{r.company} {r.kind}</span>
              {r.decision?.reason && <span className="caption">→ {r.decision.reason}</span>}
              {(r.status === 'pending' || r.status === 'approved') && (
                <button type="button" className="small" onClick={async () => {
                  if (!await confirmDialog('この申請を取り下げますか？')) return
                  try { await api.cancelExemption(r.id); await load() } catch (e) { showToast?.(errorText(e)) }
                }}>取り下げ</button>
              )}
            </div>
          ))}
        </div>
      )}
      <div className="caption u-mt6">審査の手順と基準：docs/EXEMPTION_REVIEW.md（AI に「特例の審査をして」と頼むと logs/exemption_requests.json を読んで判断します）</div>
    </div>
  )
}

function LockIos({ showToast }) {
  // 制限の状態はアプリ全体で 1 つの読み込み（lib/sharedPoll.js）。この画面を開いたときと 30 秒ごとにも読み直す
  const gate = useGateStatus({ mountRefresh: true })
  const policy = usePolicy()
  const [log, setLog] = useState(null)
  const [blocked, setBlocked] = useState([])
  const [reason, setReason] = useState('')
  const [start, setStart] = useState(nowHM(0))
  const [end, setEnd] = useState(nowHM(60))
  const [run, busy] = useAsyncAction(showToast)   // 審査の待ち中は 2 回目を受け付けない
  const [result, setResult] = useState(null)

  // 裏の読み込み（失敗しても知らせない。前の表示のまま）
  const load = async (isAlive = () => true) => {
    refreshGateStatus().catch(() => {})
    try {
      const [l, b] = await Promise.all([api.getUnlockLog(), api.getBlockedLog()])
      if (!isAlive()) return
      setLog(l); setBlocked(b.lines ?? [])
    } catch { /* 次の読み込みで直る */ }
  }
  // 最初の表示から30秒ごとに読む（load の作り直しでは張り直さない）
  usePolling(load, 30000, [], { refreshOn: [] })

  // 失敗は審査の結果と同じ欄に理由を出す
  const submit = () => run(async () => {
    setResult(null)
    let r
    try {
      r = await api.requestUnlock(reason.trim(), start, end)
    } catch (e) {
      setResult({ approved: false, judge: e?.message ?? '送信できませんでした' })
      return
    }
    setResult(r)
    showToast?.(r.approved ? `✔ 承認：${start}〜${end} の間だけ解除されます` : '✖ 却下されました')
    if (r.approved) setReason('')
    load()
  })

  const minChars = log?.min_chars ?? 60
  const gw = gate?.game_window ?? policy.game_window

  return (
    <div>
      <h1 className="ios-large-title">制限</h1>

      {/* いまの状態 */}
      <div className="ios-widget u-mb12">
        <div className="w-label">いまの状態</div>
        {!gate && <div className="caption">読み込み中…</div>}
        {gate && (
          <>
            <div className="lock-row">
              <span>🎮 ゲーム制限</span>
              <strong style={{ color: gate.game_unlocked ? 'var(--ok-text)' : 'var(--ng-text)' }}>
                {gate.game_unlocked ? '解除中' : 'ロック中'}
              </strong>
            </div>
            <div className="lock-row">
              <span>🔒 サイト制限</span>
              <strong style={{ color: gate.site_unlocked ? 'var(--ok-text)' : 'var(--ng-text)' }}>
                {gate.site_unlocked ? '解除中' : 'ロック中'}
              </strong>
            </div>
            <div className="caption u-mt6">
              {/* 本体の判定（quota_status）どおりに書く：習慣は完了（今日の PC のタイマーの計測の合計が規定時間以上）だけ。着手は数えない */}
              解除の条件：必須がすべて完了＋今日の習慣がすべて完了（今日のタイマーの合計が規定時間に達したら完了。着手は数えません）（{gate.tasks_done ? '達成' : `あと${gate.remaining?.length ?? '?'}件`}）
              ／ゲームはさらに 勉強目標の達成 と {gw.start}〜{gw.end}（固定）
            </div>
            {gate.exempt && (
              <div className="info-box u-mt8">
                💼 特例中：「{gate.exempt.title}」{gate.exempt.start}〜{gate.exempt.end}（すべての制限を外しています）
              </div>
            )}
            {gate.unlock_window && (
              <div className="info-box u-mt8">
                ✔ 承認された解除：{gate.unlock_window.start}〜{gate.unlock_window.end}
              </div>
            )}
            {(log?.exemptions_today ?? []).length > 0 && (
              <div className="caption u-mt6">
                今日の特例（Googleカレンダーの面接など。24時間以上前に作成されたもの）：
                {log.exemptions_today.map((w) => ` ${w.start}〜${w.end} ${w.title}`).join(' ／')}
              </div>
            )}
          </>
        )}
      </div>

      {/* 解除申請 */}
      <div className="ios-widget u-mb12">
        <div className="w-label">解除を申請する（AI 審査）</div>
        <div className="caption">
          何時から何時まで・何のために必要かを、事実にもとづいて{minChars}文字以上で書いてください。
          申請どおりか却下の二択です。娯楽・気分転換・「少しだけ」は却下されます。目的に対して長すぎる時間も却下されます。
        </div>
        <div className="edit-row u-mt8">
          <span className="caption">開始</span>
          <input type="time" value={start} onChange={(e) => setStart(e.target.value)} />
          <span className="caption">終了</span>
          <input type="time" value={end} onChange={(e) => setEnd(e.target.value)} />
        </div>
        <textarea className="day-setup-text" style={{ minHeight: 100, marginTop: 6 }} value={reason}
                  placeholder={'例）14:00〜15:30、A社の二次面接の事前課題として提出する動画（YouTube非公開リンク）を視聴し、感想を提出する必要がある。提出期限は本日17:00。'}
                  onChange={(e) => setReason(e.target.value)} />
        <div className="edit-row">
          <button type="button" className="primary" disabled={busy || reason.trim().length < minChars}
                  onClick={submit}>{busy ? '審査中…（最大1分）' : '申請する'}</button>
          <span className="caption">{reason.trim().length} / {minChars} 文字</span>
        </div>
        {result && (
          <div className={'info-box' + (result.approved ? '' : ' warn')} style={{ marginTop: 8 }}>
            {result.approved ? '✔ 承認' : '✖ 却下'}：{result.judge}
          </div>
        )}
      </div>

      {/* 💼 面接などの特例（AI 審査） */}
      <ExemptionSection showToast={showToast} />

      {/* 申請履歴 */}
      <div className="ios-widget u-mb12">
        <div className="w-label">申請の履歴</div>
        {log && log.logs.length === 0 && <div className="caption">まだありません</div>}
        {(log?.logs ?? []).map((l) => (
          <div key={`${l.ts}|${l.start ?? ''}|${l.end ?? ''}`} className="lock-log">
            <div className="lock-log-h">
              <span className="caption">{l.ts}</span>
              <strong style={{ color: l.approved ? 'var(--ok-text)' : 'var(--ng-text)' }}>{l.approved ? '承認' : '却下'}</strong>
              {l.start && <span className="caption">{l.start}〜{l.end}</span>}
            </div>
            <div className="lock-log-r">{l.reason}</div>
            {l.judge && <div className="caption">審査官：{l.judge}</div>}
          </div>
        ))}
      </div>

      {/* ブロックの記録 */}
      <div className="ios-widget">
        <div className="w-label">ブロックで止めたもの（直近）</div>
        {blocked.length === 0 && <div className="caption">記録なし</div>}
        {blocked.map((x, i) => <div key={`${i}:${x}`} className="caption" style={{ fontFamily: 'monospace' }}>{x}</div>)}
      </div>
    </div>
  )
}

export default LockIos
