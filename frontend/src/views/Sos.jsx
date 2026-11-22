// SOS（views/sos.py の移植）：5分タイマー＋アラーム＋ブラウザ通知
// 開始時刻は sessionStorage に残す（再読み込みしても続きから。データは持たない）。
// 本体は SOS の開始時刻を返さない（state.start_time は SOS に入ると空になる）ので、この画面を最初に開いた時刻から数える
// sessionStorage は最初の 1 回だけ読み、保存は effect で行う（描画の途中では書かない）
import { useEffect, useRef, useState } from 'react'
import * as api from '../api.js'
import { notify } from '../components/notify.js'
import { playBeep, useNow } from '../components/useNow.js'
import { BASE_TITLE } from '../lib/constants.js'
import { fmtMS } from '../lib/format.js'
import { useAsyncAction } from '../lib/useAsyncAction.js'

const SOS_MS = 5 * 60 * 1000
const KEY_START = 'sosStart'
const KEY_PLAYED = 'sosPlayed'

// sessionStorage は使えない環境（プライベートモードなど）もあるので、失敗しても止まらないように
const store = {
  get: (k) => { try { return sessionStorage.getItem(k) } catch { return null } },
  set: (k, v) => { try { sessionStorage.setItem(k, v) } catch { /* 無視 */ } },
  del: (k) => { try { sessionStorage.removeItem(k) } catch { /* 無視 */ } },
}

function Sos({ state, onStateChange, showToast }) {
  const now = useNow(250)
  const playedRef = useRef(false)
  const [run, busy] = useAsyncAction(showToast)
  // 開始時刻：前に開いていれば続きから、無ければいま
  const [startMs] = useState(() => parseInt(store.get(KEY_START), 10) || Date.now())
  useEffect(() => { store.set(KEY_START, String(startMs)) }, [startMs])

  const end = startMs + SOS_MS
  const rem = Math.max(0, end - now)
  const over = now >= end
  const remText = fmtMS(rem / 1000)

  // タブタイトルにも残り時間を表示
  const title = over ? `⏰ 戻りましょう | ${BASE_TITLE}` : `⛑ ${remText} SOS休憩 | ${BASE_TITLE}`
  useEffect(() => {
    document.title = title
  }, [title])
  useEffect(() => () => { document.title = BASE_TITLE }, [])

  useEffect(() => {
    if (over && !playedRef.current && !store.get(KEY_PLAYED)) {
      playedRef.current = true
      store.set(KEY_PLAYED, 'true')
      playBeep()
      if (document.hidden) {
        notify('⏰ 5分経過！', 'そろそろ机に戻りましょう')
      }
    }
  }, [over])

  const back = () => run(async () => {
    const st = await api.finishSos()
    store.del(KEY_START)
    store.del(KEY_PLAYED)
    onStateChange(st)
  })

  return (
    <div className={over ? 'sos-flash' : ''} style={{ borderRadius: 12, padding: 8 }}>
      <div className="warn-box">
        集中力が切れましたね。自分を責めず、一旦リセットしましょう！（5分間だけ）
      </div>
      <h2 className="u-center">緊急指令：【{state.sos_task ?? ''}】</h2>
      <div style={{ textAlign: 'center', marginTop: 10 }}>
        {over ? (
          <div className="sos-alarm">⏰ 5分経過！そろそろ机に戻りましょう</div>
        ) : (
          <div className="sos-timer">{remText}</div>
        )}
      </div>
      <div className="u-mt16">
        <button type="button" className="u-w100" onClick={back} disabled={busy}>ダッシュボードへ戻る</button>
      </div>
    </div>
  )
}

export default Sos
