import { useCallback, useEffect, useRef, useState } from 'react'

export interface RadioState {
  running: boolean
  scanning: boolean
  params: { freq_hz?: number; lna_db?: number; vga_db?: number; amp?: boolean; squelch_db?: number; label?: string; mode?: string }
  error: string | null
  started_at: number | null
  snr_db: number | null // rapport signal/bruit du canal
  open: boolean
  last_open_at: number | null
  rds: { pi: string | null; ps: string | null; rt: string | null; pty: string | null; groups: number; synced: boolean; known_ps: string | null } | null
  audio_rate_hz: number
  collecting: { done: number; total: number; freq_hz: number | null; found: number } | null
  recording: { name: string; seconds: number } | null
}

/** Etat du son cote navigateur : bloque tant que la page n'a pas recu de clic (regle des navigateurs). */
export interface AudioStatus {
  context: AudioContextState | 'absent'
  received: number // paquets recus du serveur
  played: number   // paquets programmes pour la lecture
}

const RATE = 16000
const JITTER_S = 0.35 // tampon contre les a-coups du reseau et du HackRF

/** Son de /ws/radio (PCM 16 bits, 16 kHz) joue en direct, plus l'etat JSON intercale. */
export function useRadioAudio(volume: number) {
  const [state, setState] = useState<RadioState | null>(null)
  const [audio, setAudio] = useState<AudioStatus>({ context: 'absent', received: 0, played: 0 })
  const ctxRef = useRef<AudioContext | null>(null)
  const gainRef = useRef<GainNode | null>(null)
  const volumeRef = useRef(volume)

  useEffect(() => {
    let alive = true
    let ws: WebSocket | null = null
    let retry: number | undefined
    const ctx = new AudioContext({ sampleRate: RATE })
    const gain = ctx.createGain()
    gain.gain.value = volumeRef.current
    gain.connect(ctx.destination)
    ctxRef.current = ctx
    gainRef.current = gain
    let next = 0
    let received = 0
    let played = 0
    const report = () => { if (alive) setAudio({ context: ctx.state, received, played }) }
    ctx.onstatechange = report
    ctx.resume().catch(() => {})

    // Les navigateurs n'autorisent le son qu'apres une action de l'utilisateur sur la page :
    // n'importe quel clic ou touche (Ecouter, le scanner...) le debloque.
    const unlock = () => { if (ctx.state === 'suspended') ctx.resume().catch(() => {}) }
    document.addEventListener('pointerdown', unlock, true)
    document.addEventListener('keydown', unlock, true)
    const tick = window.setInterval(report, 1000)

    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}/ws/radio`)
      ws.binaryType = 'arraybuffer'
      ws.onmessage = (ev) => {
        if (typeof ev.data === 'string') {
          if (alive) setState(JSON.parse(ev.data))
          return
        }
        received++
        const pcm = new Int16Array(ev.data as ArrayBuffer)
        if (pcm.length === 0 || ctx.state !== 'running') return
        const buf = ctx.createBuffer(1, pcm.length, RATE)
        const ch = buf.getChannelData(0)
        for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768
        const src = ctx.createBufferSource()
        src.buffer = buf
        src.connect(gain)
        const now = ctx.currentTime
        // Trop en retard ou trop en avance (onglet en arriere-plan) : on se recale.
        if (next < now + 0.02 || next > now + 1.5) next = now + JITTER_S
        src.start(next)
        next += buf.duration
        played++
      }
      ws.onclose = () => { if (alive) retry = window.setTimeout(connect, 1000) }
    }
    connect()
    return () => {
      alive = false
      window.clearTimeout(retry)
      window.clearInterval(tick)
      document.removeEventListener('pointerdown', unlock, true)
      document.removeEventListener('keydown', unlock, true)
      ws?.close()
      ctx.close().catch(() => {})
      ctxRef.current = null
    }
  }, [])

  useEffect(() => {
    volumeRef.current = volume
    if (gainRef.current) gainRef.current.gain.value = volume
  }, [volume])

  const resume = useCallback(() => { ctxRef.current?.resume().catch(() => {}) }, [])

  return { state, audio, suspended: audio.context === 'suspended', resume }
}
