import { useEffect, useRef, useState } from 'react'
import type { Status } from '../types'

export type Link = 'connexion' | 'en direct' | 'hors ligne'

/** Etat du materiel pousse par le backend (WebSocket), avec reconnexion automatique. */
export function useStatus(): { status: Status | null; link: Link } {
  const [status, setStatus] = useState<Status | null>(null)
  const [link, setLink] = useState<Link>('connexion')
  const retry = useRef<number | undefined>(undefined)

  useEffect(() => {
    let ws: WebSocket | null = null
    let closed = false

    const open = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}/ws/status`)
      ws.onopen = () => setLink('en direct')
      ws.onmessage = (ev) => setStatus(JSON.parse(ev.data) as Status)
      ws.onclose = () => {
        setLink('hors ligne')
        if (!closed) retry.current = window.setTimeout(open, 3000)
      }
      ws.onerror = () => ws?.close()
    }

    open()
    return () => {
      closed = true
      window.clearTimeout(retry.current)
      ws?.close()
    }
  }, [])

  return { status, link }
}
