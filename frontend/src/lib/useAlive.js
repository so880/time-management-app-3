// 部品が画面にある間だけ true の ref（閉じたあとに返事が届いても state を書かないために使う）
import { useEffect, useRef } from 'react'

export function useAlive() {
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  return alive
}
