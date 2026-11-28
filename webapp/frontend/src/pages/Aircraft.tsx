import { useEffect, useState } from 'react'
import { api, cardinal } from '../api'
import { Card, Field } from '../components/Card'
import { StatusPill } from '../components/StatusPill'
import type { Status } from '../types'

export interface Plane {
  icao: string
  callsign: string | null
  altitude_ft: number | null
  lat: number | null
  lon: number | null
  speed_kt: number | null
  track_deg: number | null
  vertical_rate_fpm: number | null
  azimuth_deg: number | null
  elevation_deg: number | null
  range_km: number | null
  messages: number
  seen_s_ago: number
  position_s_ago: number | null
  trail: [number, number][]
}

interface AdsbState {
  running: boolean
  settings: { lna_db: number; vga_db: number; amp: boolean }
  error: string | null
  started_at: number | null
  signal_level: number
  frames_seen: number
  frames_valid: number
  messages_per_s: number
  aircraft: Plane[]
}

const SIZE = 420
const C = SIZE / 2
const R = C - 26
const RINGS = [25, 50, 100, 200]

/** Vue radar : station au centre, nord en haut, distance au sol. */
function Radar({ planes, maxKm, selected, onSelect, station }: {
  planes: Plane[]; maxKm: number; selected: string | null; onSelect: (icao: string) => void
  station: { lat: number; lon: number }
}) {
  const toXY = (lat: number, lon: number): [number, number] => {
    const dy = (lat - station.lat) * 111.32
    const dx = (lon - station.lon) * 111.32 * Math.cos((station.lat * Math.PI) / 180)
    return [C + (dx / maxKm) * R, C - (dy / maxKm) * R]
  }
  return (
    <svg className="radar" viewBox={`0 0 ${SIZE} ${SIZE}`} role="img" aria-label="Carte radar des avions">
      {RINGS.filter((k) => k <= maxKm).map((k) => (
        <g key={k}>
          <circle cx={C} cy={C} r={(k / maxKm) * R} className="dial-ring" />
          <text x={C + (k / maxKm) * R * 0.7071 + 4} y={C - (k / maxKm) * R * 0.7071 - 4} className="track-el">{k} km</text>
        </g>
      ))}
      <circle cx={C} cy={C} r={R} className="dial-ring" />
      {([['N', 0], ['E', 90], ['S', 180], ['O', 270]] as const).map(([label, deg]) => {
        const t = ((deg - 90) * Math.PI) / 180
        return <text key={label} x={C + (R + 14) * Math.cos(t)} y={C + (R + 14) * Math.sin(t)} className="dial-label">{label}</text>
      })}
      <circle cx={C} cy={C} r={4} className="radar-station" />
      {planes.filter((p) => p.lat !== null && p.lon !== null).map((p) => {
        const [x, y] = toXY(p.lat!, p.lon!)
        const trail = p.trail.map(([la, lo]) => toXY(la, lo))
        const sel = selected === p.icao
        return (
          <g key={p.icao} className={sel ? 'plane plane-sel' : 'plane'} onClick={() => onSelect(p.icao)}>
            {trail.length > 1 && <polyline points={trail.map((q) => q.join(',')).join(' ')} className="plane-trail" />}
            <g transform={`translate(${x} ${y}) rotate(${p.track_deg ?? 0})`}>
              <path d="M0 -8 L5 6 L0 3 L-5 6 Z" className="plane-icon" />
            </g>
            <text x={x + 9} y={y - 6} className="plane-label">{p.callsign ?? p.icao}</text>
            {p.altitude_ft !== null && <text x={x + 9} y={y + 6} className="plane-sub">{Math.round(p.altitude_ft / 100)}</text>}
          </g>
        )
      })}
    </svg>
  )
}

/** Vue ciel : meme representation que les satellites (azimut autour, hauteur vers le centre). */
function Sky({ planes, selected, onSelect, mount }: {
  planes: Plane[]; selected: string | null; onSelect: (icao: string) => void; mount: { az: number; el: number } | null
}) {
  const xy = (az: number, el: number): [number, number] => {
    const r = R * (1 - Math.max(0, Math.min(90, el)) / 90)
    const a = ((az - 90) * Math.PI) / 180
    return [C + r * Math.cos(a), C + r * Math.sin(a)]
  }
  return (
    <svg className="radar" viewBox={`0 0 ${SIZE} ${SIZE}`} role="img" aria-label="Avions dans le ciel">
      {[1, 2 / 3, 1 / 3].map((k) => <circle key={k} cx={C} cy={C} r={R * k} className="dial-ring" />)}
      <text x={C + 4} y={C - R / 3 - 4} className="track-el">60°</text>
      <text x={C + 4} y={C - (2 * R) / 3 - 4} className="track-el">30°</text>
      {([['N', 0], ['E', 90], ['S', 180], ['O', 270]] as const).map(([label, deg]) => {
        const t = ((deg - 90) * Math.PI) / 180
        return <text key={label} x={C + (R + 14) * Math.cos(t)} y={C + (R + 14) * Math.sin(t)} className="dial-label">{label}</text>
      })}
      {planes.filter((p) => p.azimuth_deg !== null && p.elevation_deg !== null && p.elevation_deg >= 0).map((p) => {
        const [x, y] = xy(p.azimuth_deg!, p.elevation_deg!)
        return (
          <g key={p.icao} className={selected === p.icao ? 'plane plane-sel' : 'plane'} onClick={() => onSelect(p.icao)}>
            <circle cx={x} cy={y} r={5} className="plane-dot" />
            <text x={x + 9} y={y} className="plane-label">{p.callsign ?? p.icao}</text>
          </g>
        )
      })}
      {mount && (() => {
        const [mx, my] = xy(mount.az, mount.el)
        return <g><circle cx={mx} cy={my} r={7} className="track-mount" /><text x={mx + 10} y={my + 12} className="track-mount-label">monture</text></g>
      })()}
    </svg>
  )
}

export function Aircraft({ status, onListen }: { status: Status | null; onListen: (p: Plane) => void }) {
  const [state, setState] = useState<AdsbState | null>(null)
  const [view, setView] = useState<'radar' | 'ciel'>('radar')
  const [maxKm, setMaxKm] = useState(100)
  const [selected, setSelected] = useState<string | null>(null)
  const [lna, setLna] = useState(40)
  const [vga, setVga] = useState(40)
  const [amp, setAmp] = useState(false)
  const [message, setMessage] = useState<{ tone: 'ok' | 'warn'; text: string } | null>(null)

  useEffect(() => {
    let alive = true
    const tick = () => api<AdsbState>('/api/adsb').then((s) => alive && setState(s)).catch(() => {})
    tick()
    const id = window.setInterval(tick, 1000)
    return () => { alive = false; window.clearInterval(id) }
  }, [])

  const start = async () => {
    try {
      await api('/api/adsb/start', { lna_db: lna, vga_db: vga, amp })
      setMessage(null)
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }
  const stop = () => api('/api/adsb/stop', {}).catch(() => {})

  const planes = state?.aircraft ?? []
  const sel = planes.find((p) => p.icao === selected) ?? null
  const station = { lat: status?.station.latitude_deg ?? 0, lon: status?.station.longitude_deg ?? 0 }
  const mountReady = status?.mount.state === 'connecte'
  const mount = mountReady && status!.mount.azimuth_deg !== null && status!.mount.elevation_deg !== null
    ? { az: status!.mount.azimuth_deg!, el: status!.mount.elevation_deg! } : null

  const point = async (p: Plane) => {
    if (p.azimuth_deg === null || p.elevation_deg === null) return
    try {
      await api('/api/mount/goto', { azimuth_deg: p.azimuth_deg, elevation_deg: Math.max(1, p.elevation_deg) })
      setMessage({ tone: 'ok', text: `Monture en route vers ${p.callsign ?? p.icao} (${p.azimuth_deg.toFixed(0)}° / ${p.elevation_deg.toFixed(0)}°).` })
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }

  const uptime = state?.started_at ? Math.round(Date.now() / 1000 - state.started_at) : 0

  return (
    <div className="aircraft">
      <div className="air-top">
        <Card title="Récepteur 1090 MHz" className="air-ctrl" aside={
          <StatusPill tone={state?.running ? 'ok' : state?.error ? 'off' : 'idle'}
            label={state?.running ? 'En réception' : state?.error ? 'Erreur' : 'Arrêté'} />
        }>
          <div className="air-gains">
            <label>LNA<select value={lna} disabled={state?.running} onChange={(e) => setLna(Number(e.target.value))}>
              {[0, 8, 16, 24, 32, 40].map((v) => <option key={v} value={v}>{v} dB</option>)}</select></label>
            <label>VGA<select value={vga} disabled={state?.running} onChange={(e) => setVga(Number(e.target.value))}>
              {[0, 10, 20, 30, 40, 50, 62].map((v) => <option key={v} value={v}>{v} dB</option>)}</select></label>
            <label className="check"><input type="checkbox" checked={amp} disabled={state?.running} onChange={(e) => setAmp(e.target.checked)} />Ampli +14 dB</label>
          </div>
          {state?.running
            ? <button className="stop air-btn" onClick={stop}>Arrêter la réception</button>
            : <button className="plan air-btn air-start" onClick={start}>Démarrer la réception</button>}
          <div className="fields air-stats">
            <Field label="Avions" value={planes.length} mono />
            <Field label="Messages / s" value={state?.messages_per_s ?? 0} mono />
            <Field label="Messages valides" value={state?.frames_valid ?? 0} mono />
            <Field label="Niveau du signal" value={state ? state.signal_level.toFixed(1) : '—'} mono />
            <Field label="Durée" value={state?.running ? `${Math.floor(uptime / 60)} min ${String(uptime % 60).padStart(2, '0')}` : '—'} mono />
          </div>
          {state?.error && <p className="note">{state.error}</p>}
          {message && <p className={message.tone === 'ok' ? 'banner banner-ok' : 'banner banner-warn'}>{message.text}</p>}
          {state?.running && uptime > 20 && (state.frames_valid ?? 0) === 0 && (
            <p className="note">Aucun message reçu : vérifie l'antenne (une antenne 1090 MHz, ≈ 6,9 cm de fil vertical sur la SMA, capte le mieux) et sa prise.</p>
          )}
          <p className="hint">Le HackRF ne fait qu'une chose à la fois : pas de réception ADS-B pendant une capture satellite.</p>
        </Card>

        <Card title={view === 'radar' ? 'Radar' : 'Ciel'} className="air-view" aside={
          <div className="air-view-ctrl">
            {view === 'radar' && (
              <div className="seg" role="group" aria-label="Portée">
                {[50, 100, 200].map((k) => <button key={k} className={maxKm === k ? 'seg-on' : ''} onClick={() => setMaxKm(k)}>{k} km</button>)}
              </div>
            )}
            <div className="seg" role="group" aria-label="Vue">
              <button className={view === 'radar' ? 'seg-on' : ''} onClick={() => setView('radar')}>Radar</button>
              <button className={view === 'ciel' ? 'seg-on' : ''} onClick={() => setView('ciel')}>Ciel</button>
            </div>
          </div>
        }>
          {view === 'radar'
            ? <Radar planes={planes} maxKm={maxKm} selected={selected} onSelect={setSelected} station={station} />
            : <Sky planes={planes} selected={selected} onSelect={setSelected} mount={mount} />}
        </Card>

        <Card title={sel ? (sel.callsign ?? sel.icao) : 'Avion'} className="air-detail">
          {sel ? (
            <>
              <div className="fields">
                <Field label="Adresse OACI" value={sel.icao} mono />
                <Field label="Altitude" value={sel.altitude_ft !== null ? `${sel.altitude_ft.toLocaleString('fr-FR')} ft` : '—'} mono />
                <Field label="Vitesse" value={sel.speed_kt !== null ? `${Math.round(sel.speed_kt)} kt` : '—'} mono />
                <Field label="Cap" value={sel.track_deg !== null ? `${Math.round(sel.track_deg)}°` : '—'} mono />
                <Field label="Taux vertical" value={sel.vertical_rate_fpm !== null ? `${sel.vertical_rate_fpm > 0 ? '+' : ''}${sel.vertical_rate_fpm} ft/min` : '—'} mono />
                <Field label="Distance" value={sel.range_km !== null ? `${sel.range_km.toFixed(1)} km` : '—'} mono />
                <Field label="Azimut / hauteur" value={sel.azimuth_deg !== null && sel.elevation_deg !== null
                  ? `${sel.azimuth_deg.toFixed(0)}° ${cardinal(sel.azimuth_deg)} / ${sel.elevation_deg.toFixed(1)}°` : '—'} mono />
                <Field label="Vu il y a" value={`${sel.seen_s_ago.toFixed(0)} s`} mono />
              </div>
              <div className="air-actions">
                <button className="plan air-listen" onClick={() => onListen(sel)}>Écouter</button>
                <button className="ghost" disabled={!mountReady || sel.azimuth_deg === null || (sel.elevation_deg ?? -1) < 0}
                  onClick={() => point(sel)}>Pointer la monture</button>
              </div>
              <p className="hint">Écouter met le radar en pause : le HackRF ne fait qu'une chose à la fois.</p>
            </>
          ) : <p className="hint">Clique un avion sur la carte ou dans la liste.</p>}
        </Card>
      </div>

      {planes.length > 0 && (
        <table className="table air-table">
          <thead>
            <tr><th>Indicatif</th><th>OACI</th><th>Altitude</th><th>Vitesse</th><th>Cap</th><th>Distance</th><th>Azimut</th><th>Hauteur</th><th>Messages</th><th>Vu</th></tr>
          </thead>
          <tbody>
            {planes.map((p) => (
              <tr key={p.icao} className={selected === p.icao ? 'row row-open' : 'row'} onClick={() => setSelected(p.icao)}>
                <td className="sat">{p.callsign ?? '—'}</td>
                <td className="mono">{p.icao}</td>
                <td className="mono">{p.altitude_ft !== null ? `${p.altitude_ft.toLocaleString('fr-FR')} ft` : '—'}</td>
                <td className="mono">{p.speed_kt !== null ? `${Math.round(p.speed_kt)} kt` : '—'}</td>
                <td className="mono">{p.track_deg !== null ? `${Math.round(p.track_deg)}°` : '—'}</td>
                <td className="mono">{p.range_km !== null ? `${p.range_km.toFixed(1)} km` : '—'}</td>
                <td className="mono">{p.azimuth_deg !== null ? `${p.azimuth_deg.toFixed(0)}° ${cardinal(p.azimuth_deg)}` : '—'}</td>
                <td className="mono">{p.elevation_deg !== null ? `${p.elevation_deg.toFixed(1)}°` : '—'}</td>
                <td className="mono">{p.messages}</td>
                <td className="mono">{p.seen_s_ago.toFixed(0)} s</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
