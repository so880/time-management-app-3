// 1秒（既定）ごとに現在時刻(ms)を返すフック。タイマー表示用。
import { useEffect, useState } from 'react'

export function useNow(intervalMs = 1000) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), intervalMs)
    return () => clearInterval(id)
  }, [intervalMs])
  return now
}

// 分の境目ごとに現在時刻(ms)を返すフック（時刻を「HH:MM」でしか使わない画面用。毎秒は描き直さない）
export function useMinuteNow() {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    let t = 0
    const tick = () => {
      const n = Date.now()
      setNow(n)
      t = setTimeout(tick, 60000 - (n % 60000) + 15)
    }
    t = setTimeout(tick, 60000 - (Date.now() % 60000) + 15)
    return () => clearTimeout(t)
  }, [])
  return now
}

// アラーム音（既存と同じ：矩形波440Hzを1.5秒）
// AudioContext はブラウザが同時に持てる数に限りがあるので、1 つを作って使い回す（鳴らすたびに作らない）
let actx = null
export function playBeep() {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext
    if (!Ctx) return
    if (!actx || actx.state === 'closed') actx = new Ctx()
    if (actx.state === 'suspended') actx.resume().catch(() => {})
    const osc = actx.createOscillator()
    osc.type = 'square'
    osc.frequency.setValueAtTime(440, actx.currentTime)
    osc.connect(actx.destination)
    osc.onended = () => osc.disconnect()
    osc.start()
    osc.stop(actx.currentTime + 1.5)
  } catch {
    /* 音が出せない環境では何もしない */
  }
}
