import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Vite公式ドキュメント準拠の設定
// https://vite.dev/config/
// - 本体（FastAPI）へは Vite の proxy で中継する（https://vite.dev/config/server-options#server-proxy）。
//   画面からは同じオリジンの /api /bg を呼ぶだけなので、本体の番号を画面のコードに書かない
// - 本体の番号は起動役（launcher.py）が環境変数 LIFEAPP_API_PORT で渡す（8000 が使用中なら別の番号）
// - 画面の番号は launcher.py が --port と --strictPort で渡す（空いている番号を選んで固定）
const apiPort = Number(process.env.LIFEAPP_API_PORT) || 8000
const apiTarget = `http://127.0.0.1:${apiPort}`

// - スマホ・iPad からは Tailscale Serve（https://<PC の名前>.ts.net → 127.0.0.1:<この番号>）で開く（docs/PHONE.md）。
//   待ち受けは 127.0.0.1 のまま（LAN には開かない：host を変えない）。Vite は知らないホスト名の要求を断るので
//   （https://vite.dev/config/server-options#server-allowedhosts）、Tailscale の名前（*.ts.net）だけ足す。
//   localhost・127.0.0.1 は既定で許可される。本人のアカウントか・どの操作を許すかは本体（backend/app/remote_access.py）が確かめる
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    allowedHosts: ['.ts.net'],
    proxy: {
      '/api': apiTarget,
      '/bg': apiTarget,
    },
  },
})
