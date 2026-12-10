import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
// 見た目（CSS）。読む順番が上書きの順番なので、並べ替えるときは注意
// - tokens.css：色・文字・間隔・動きの変数（--*）だけ。最初に読む
// - base.css：要素の初期値と旧画面（集中モード・起動画面・習慣ロック・就活・在席判定など。body.liquid-glass 系）
// - home*.css：ホーム（DirSoft.jsx）と下のタブバー
// - soft-parts.css：ホーム以外のタブの共通部品（screens/shared/parts.jsx）
// - tab-*.css：今日／カレンダー／マネー／その他 のタブごと
// - phone.css：スマホのホーム（iPhone から Tailscale 経由で開いたとき。screens/phone/PhoneHome.jsx）
// - home-next.css：ホームの案A「次の1つ」（2026-12-07）。home-soft.css の後に読む
// - day-setup.css：起動時の「やることを決める」（fullscreen/DaySetup.jsx）
// - utils.css：小さな決まった余白・幅（u-*）。最後に読む
import './styles/tokens.css'
import './styles/base.css'
import './styles/home.css'
import './styles/home-base.css'
import './styles/home-island.css'
import './styles/home-soft.css'
import './styles/soft-parts.css'
import './styles/tab-life.css'
import './styles/tab-cal.css'
import './styles/tab-money.css'
import './styles/tab-more.css'
import './styles/notion.css'
import './styles/sheet.css'
import './styles/home-next.css'
import './styles/phone.css'
import './styles/day-setup.css'
import './styles/utils.css'
import App from './App.jsx'
import { STANDBY_BODY, STANDBY_TITLE, startTabGuard } from './lib/tabGuard.js'
import { startUxLog, stopUxLog } from './lib/uxlog.js'   // 操作の記録（既定はオフ。docs/UXLOG.md）

// React公式の標準的なエントリーポイント（Vite雛形と同じ形）。
// ただし同じブラウザでアプリを使うタブは1枚だけ（lib/tabGuard.js）：使う側に決まってから画面を動かし、
// 待機に回ったら React ごと片付けて、短い案内だけを残す（本人がこのタブに戻ると読み直して使う側になる）
const rootEl = document.getElementById('root')
let root = null

startTabGuard({
  onActive: () => {
    if (root) return
    startUxLog()
    root = createRoot(rootEl)
    root.render(
      <StrictMode>
        <App />
      </StrictMode>,
    )
  },
  onStandby: () => {
    // 待機中のタブが裏で動き続けて重くならないように：以後の API 通信は api.js が止め（fcDead）、
    // 画面は React ごと片付ける。片付けで各部品の後始末（定期読み込み・時計）が走り、環境音の iframe も消える
    stopUxLog()
    window.fcDead = true
    if (root) { root.unmount(); root = null }
    const box = document.createElement('div')
    box.className = 'retired'
    const title = document.createElement('strong')
    title.textContent = STANDBY_TITLE
    const body = document.createElement('p')
    body.textContent = STANDBY_BODY
    box.append(title, body)
    rootEl.replaceChildren(box)
    document.title = `（待機中）${document.title.replace(/^（待機中）/, '')}`
  },
})
