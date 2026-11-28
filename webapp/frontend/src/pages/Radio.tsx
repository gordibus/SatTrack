import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { Card, Field } from '../components/Card'
import { ACTIVE_DB, FrequencySets, type FreqEntry, type FreqSet } from '../components/FrequencySets'
import { duration, Recordings } from '../components/Recordings'
import { mhz, Scanner, type RdsNames, type ScanRequest, type ScanResult } from '../components/Scanner'
import { StatusPill } from '../components/StatusPill'
import { useRadioAudio } from '../hooks/useRadioAudio'
import type { Plane } from './Aircraft'

interface Suggestion { phase: string; reason: string; roles: string[]; set: { id: string; name: string } | null; channels: FreqEntry[] }
interface Target { freq_hz: number; label: string; mode: string; channel?: string }

const MODE_LABEL: Record<string, string> = { am: 'AM', nfm: 'FM étroite', wfm: 'FM' }
const fromEntry = (e: FreqEntry): Target => ({ freq_hz: e.freq_hz, channel: e.channel, label: e.label, mode: e.mode })

/** Rapport signal/bruit du canal, de -5 a +30 dB, avec le seuil du silencieux. */
function LevelMeter({ snr, squelch, open }: { snr: number | null; squelch: number; open: boolean }) {
  const pos = (db: number) => `${Math.max(0, Math.min(100, ((db + 5) / 35) * 100))}%`
  const rel = snr
  return (
    <div className="meter" aria-label="Niveau du canal">
      <div className={open ? 'meter-fill meter-open' : 'meter-fill'} style={{ width: rel === null ? '0%' : pos(rel) }} />
      {squelch > 0 && <div className="meter-mark" style={{ left: pos(squelch) }} title="Seuil du silencieux" />}
      <span className="meter-text mono">{rel === null ? '—' : `${rel >= 0 ? '+' : ''}${rel.toFixed(1)} dB`}</span>
    </div>
  )
}

export function Radio({ target, onClearTarget, onBackToRadar }: {
  target: Plane | null; onClearTarget: () => void; onBackToRadar: () => void
}) {
  const [volume, setVolume] = useState(0.8)
  const { state, audio, suspended, resume } = useRadioAudio(volume)
  const [sets, setSets] = useState<FreqSet[]>([])
  const [prefill, setPrefill] = useState<{ channel: string; mode: string; label?: string; at: number } | null>(null)
  const [denoise, setDenoise] = useState(true)
  const [rdsNames, setRdsNames] = useState<RdsNames>({})
  const [roles, setRoles] = useState<Record<string, string>>({})
  const [scan, setScan] = useState<ScanResult | null>(null)
  const [scanning, setScanning] = useState(false)
  const [suggestion, setSuggestion] = useState<Suggestion | null>(null)
  const [squelch, setSquelch] = useState(6)
  const [lna, setLna] = useState(32)
  const [vga, setVga] = useState(30)
  const [amp, setAmp] = useState(false)
  const [message, setMessage] = useState<{ tone: 'ok' | 'warn'; text: string } | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const started = useRef<string | null>(null)

  const loadSets = async () => {
    const d = await api<{ roles: Record<string, string>; sets: FreqSet[] }>('/api/radio/sets')
    setSets(d.sets)
    setRoles(d.roles)
    return d.sets
  }

  useEffect(() => {
    loadSets().catch((e) => setMessage({ tone: 'warn', text: (e as Error).message }))
    api<RdsNames>('/api/radio/rds-names').then(setRdsNames).catch(() => {})
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])

  const listen = async (t: Target, gains = { lna, vga, amp }) => {
    setMessage(null)
    try {
      await api('/api/radio/start', {
        ...(t.channel ? { channel: t.channel } : { freq_hz: t.freq_hz }),
        label: t.label, mode: t.mode, lna_db: gains.lna, vga_db: gains.vga, amp: gains.amp, squelch_db: squelch, denoise,
      })
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }
  const stop = () => api('/api/radio/stop', {}).catch(() => {})

  // Noms RDS : relus a chaque nom trouve pendant la recherche, et a la fin.
  const found = state?.collecting?.found
  const collectingNow = !!state?.collecting
  useEffect(() => {
    api<RdsNames>('/api/radio/rds-names').then(setRdsNames).catch(() => {})
  }, [found, collectingNow, state?.rds?.ps])

  // Arrivee depuis le radar : frequences probables, puis ecoute de la premiere.
  useEffect(() => {
    if (!target) { setSuggestion(null); return }
    api<Suggestion>('/api/radio/suggest', {
      altitude_ft: target.altitude_ft, vertical_rate_fpm: target.vertical_rate_fpm,
      speed_kt: target.speed_kt, lat: target.lat, lon: target.lon,
    }).then((s) => {
      setSuggestion(s)
      if (started.current !== target.icao && s.channels.length) {
        started.current = target.icao
        listen(fromEntry(s.channels[0]))
      }
    }).catch((e) => setMessage({ tone: 'warn', text: (e as Error).message }))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target])

  const runScan = async (req: ScanRequest): Promise<ScanResult | null> => {
    setScanning(true)
    setMessage(null)
    try {
      const r = await api<ScanResult>('/api/radio/scan', req)
      setScan(r)
      return r
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
      return null
    } finally {
      setScanning(false)
    }
  }

  const findActive = async () => {
    const r = await runScan({ band: 'aviation', seconds: 8 })
    if (!r || !suggestion) return
    const lvl = (e: FreqEntry) => r.levels[String(e.freq_hz)] ?? -99
    const best = [...suggestion.channels].sort((a, b) => lvl(b) - lvl(a))[0]
    if (best && lvl(best) >= ACTIVE_DB) {
      listen(fromEntry(best))
      setMessage({ tone: 'ok', text: `Le plus actif pendant le scan : ${best.label} (${best.channel}).` })
    } else {
      setMessage({ tone: 'warn', text: 'Personne n\'a parlé sur ces fréquences pendant le scan : réessaie, les échanges sont brefs.' })
    }
  }

  const pushSquelch = (v: number) => {
    setSquelch(v)
    api('/api/radio/squelch', { squelch_db: v }).catch(() => {})
  }
  const toggleDenoise = (on: boolean) => {
    setDenoise(on)
    api('/api/radio/denoise', { on }).catch(() => {})
  }
  const changeGains = (g: { lna: number; vga: number; amp: boolean }) => {
    setLna(g.lna); setVga(g.vga); setAmp(g.amp)
    const p = state?.params
    if (state?.running && p?.freq_hz) listen({ freq_hz: p.freq_hz, label: p.label ?? '', mode: p.mode ?? 'am' }, g)
  }

  const p = state?.params ?? {}
  const current = state?.running ? p.freq_hz : undefined
  const levels = scan?.levels ?? {}
  const lastTalk = state?.last_open_at ? Math.max(0, Math.round(now / 1000 - state.last_open_at)) : null
  const chanRow = (e: FreqEntry) => (
    <button key={e.id} className={current === e.freq_hz ? 'chan chan-on' : 'chan'} onClick={() => listen(fromEntry(e))}>
      <span className="chan-name mono">{e.channel}</span>
      <span className="chan-label">{e.label}</span>
      <span className="mono sub">{levels[String(e.freq_hz)] !== undefined ? `+${levels[String(e.freq_hz)].toFixed(0)} dB` : ''}</span>
    </button>
  )
  const scanner = (
    <Scanner result={scan} scanning={scanning || !!state?.scanning} current={current} onScan={runScan}
      names={rdsNames} collecting={state?.collecting ?? null}
      onCollect={(freqs_hz) => api('/api/radio/rds-names/collect', { freqs_hz, seconds_each: 6 })
        .catch((e) => setMessage({ tone: 'warn', text: (e as Error).message }))}
      onCancelCollect={() => api('/api/radio/rds-names/cancel', {}).catch(() => {})}
      onListen={(freq_hz, mode, label) => listen({ freq_hz, mode, label })}
      onAdd={(channel, mode, label) => setPrefill({ channel, mode, label, at: Date.now() })} />
  )

  return (
    <div className="page radio">
      {message && <p className={message.tone === 'ok' ? 'banner banner-ok' : 'banner banner-warn'}>{message.text}</p>}
      {suspended && <button className="plan radio-unmute" onClick={resume}>Cliquer pour activer le son</button>}

      <div className="radio-top">
        <Card title="Récepteur" className="radio-rx" aside={
          <StatusPill tone={state?.scanning || scanning ? 'warn' : state?.running ? 'ok' : state?.error ? 'off' : 'idle'}
            label={state?.scanning || scanning ? 'Scan…' : state?.running ? 'En écoute' : state?.error ? 'Erreur' : 'Arrêté'} />
        }>
          <div className="rx-freq">
            <span className="rx-mhz mono">{current ? mhz(current) : '—'}</span><span className="rx-unit">MHz</span>
            {state?.running && <span className="mode-tag">{MODE_LABEL[p.mode ?? 'am']}</span>}
            {state?.running && <span className={state.open ? 'talk talk-on' : 'talk'}>{state.open ? 'Parole' : 'Silence'}</span>}
          </div>
          {state?.running && (state.rds?.ps || state.rds?.known_ps)
            ? <div className="rds">
                <span className={state.rds.ps ? 'rds-ps mono' : 'rds-ps rds-wait mono'}
                  title={state.rds.ps ? 'Nom reçu en RDS' : 'Nom mémorisé, en attente du RDS'}>{state.rds.ps ?? state.rds.known_ps}</span>
                {state.rds.pty && state.rds.pty !== 'Aucun' && <span className="mode-tag">{state.rds.pty}</span>}
                {state.rds.rt && <div className="rds-rt">{state.rds.rt}</div>}
              </div>
            : <div className="sub">{state?.running
                ? (p.mode === 'wfm' ? (state.rds?.groups ? 'RDS : nom en cours de réception…' : `${p.label || 'Fréquence libre'} · recherche du RDS…`)
                  : (p.label || 'Fréquence libre'))
                : 'Choisis une fréquence dans le scanner ou dans tes jeux.'}</div>}
          <LevelMeter snr={state?.running ? state.snr_db : null} squelch={squelch} open={!!state?.open} />
          <div className="rx-sliders">
            <label>Volume <span className="mono">{Math.round(volume * 100)} %</span>
              <input type="range" min={0} max={1.5} step={0.05} value={volume} onChange={(e) => setVolume(Number(e.target.value))} /></label>
            <label>Silencieux <span className="mono">{squelch === 0 ? 'coupé' : `${squelch} dB`}</span>
              <input type="range" min={0} max={20} step={1} value={squelch} onChange={(e) => pushSquelch(Number(e.target.value))} /></label>
          </div>
          <div className="air-gains">
            <label>LNA<select value={lna} onChange={(e) => changeGains({ lna: Number(e.target.value), vga, amp })}>
              {[0, 8, 16, 24, 32, 40].map((v) => <option key={v} value={v}>{v} dB</option>)}</select></label>
            <label>VGA<select value={vga} onChange={(e) => changeGains({ lna, vga: Number(e.target.value), amp })}>
              {[0, 10, 20, 30, 40, 50].map((v) => <option key={v} value={v}>{v} dB</option>)}</select></label>
            <label className="check"><input type="checkbox" checked={amp} onChange={(e) => changeGains({ lna, vga, amp: e.target.checked })} />Ampli +14 dB</label>
            <label className="check" title="Retire le souffle estimé pendant les pauses de la voix">
              <input type="checkbox" checked={denoise} onChange={(e) => toggleDenoise(e.target.checked)} />Réduction de bruit</label>
          </div>
          <div className="fields air-stats">
            <Field label="Dernière parole" value={lastTalk === null ? '—' : lastTalk < 2 ? 'maintenant' : `il y a ${lastTalk} s`} mono />
            <Field label="Son du navigateur" value={audio.context === 'running'
              ? (state?.running ? (audio.played > 0 ? 'en lecture' : 'en attente du son…') : 'prêt')
              : audio.context === 'suspended' ? 'bloqué : clique sur la page' : audio.context === 'closed' ? 'fermé' : '—'} />
            <Field label="Signal / bruit" value={state?.snr_db != null ? `${state.snr_db.toFixed(1)} dB` : '—'} mono />
          </div>
          {state?.error && <p className="note">{state.error}</p>}
          <div className="rx-actions">
            {state?.running && current && <button className="ghost" onClick={() => {
              const name = state.rds?.ps ?? state.rds?.known_ps ?? (p.label && !p.label.endsWith('MHz') ? p.label : '')
              setPrefill({ channel: mhz(current), mode: p.mode ?? 'am', label: name ?? '', at: Date.now() })
              window.setTimeout(() => document.querySelector('.set-form')?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 50)
            }}>☆ Ajouter à un jeu{state.rds?.ps ? ` (${state.rds.ps})` : ''}</button>}
            {state?.running && (state.recording
              ? <button className="rec rec-on" onClick={() => api('/api/radio/record/stop', {}).catch(() => {})}>
                  ■ Arrêter l'enregistrement <span className="mono">{duration(state.recording.seconds)}</span></button>
              : <button className="rec" disabled={!!state.collecting}
                  onClick={() => api('/api/radio/record/start', {}).catch((e) => setMessage({ tone: 'warn', text: (e as Error).message }))}>
                  ● Enregistrer</button>)}
            {state?.running && <button className="stop air-btn" onClick={stop}>Arrêter l'écoute</button>}
            {target && <button className="ghost" onClick={onBackToRadar}>Revenir au radar</button>}
          </div>
        </Card>

        {target ? (
          <Card title={target.callsign ?? target.icao} className="radio-plane" aside={
            <button className="ghost small" onClick={onClearTarget} title="Oublier cet avion">✕</button>}>
            {suggestion && <>
              <div className="fields">
                <Field label="Phase de vol" value={suggestion.phase} />
                <Field label="Altitude" value={target.altitude_ft !== null ? `${target.altitude_ft.toLocaleString('fr-FR')} ft` : '—'} mono />
                <Field label="Distance de chez toi" value={target.range_km !== null ? `${target.range_km.toFixed(1)} km` : '—'} mono />
              </div>
              <p className="sub">{suggestion.reason}{suggestion.set ? ` · jeu « ${suggestion.set.name} »` : ''}</p>
              {suggestion.channels.length > 0 ? <>
                <div className="chan-list">{suggestion.channels.map((c) => chanRow(c))}</div>
                <button className="plan air-btn" disabled={scanning || state?.scanning} onClick={findActive}>
                  {scanning ? 'Scan en cours (8 s)…' : 'Trouver la fréquence active'}</button>
              </> : <p className="note">Aucune fréquence de ce rôle dans tes jeux : lance un scan et essaie les « autres fréquences actives »,
                ou ajoute la fréquence (rôle « {suggestion.roles.map((r) => roles[r] ?? r).join(', ') || '—'} ») dans un jeu.</p>}
            </>}
          </Card>
        ) : scanner}
      </div>

      {target && scanner}

      <FrequencySets sets={sets} roles={roles} levels={levels} current={current} prefill={prefill}
        onListen={(e) => listen(fromEntry(e))} onChanged={loadSets} />

      <Recordings refresh={state?.recording?.name ?? null} />

      <p className="hint radio-foot">Enregistrer ou diffuser des communications privées (aviation, marine, PMR…) est interdit en France.</p>
    </div>
  )
}
