import { useEffect, useState } from 'react'
import { api } from '../api'
import { Card } from './Card'

export interface Band { key: string; label: string; lo_hz: number; hi_hz: number; mode: string; grid_hz: number; note: string }
export interface Active {
  freq_hz: number
  above_floor_db: number
  known: { set: string; label: string; channel: string; mode: string } | null
  rds: { ps: string; pi: string; pty: string } | null // nom deja recu lors d'une ecoute
}
export interface ScanResult {
  band: Band
  seconds: number
  floor_db: number
  active: Active[]
  levels: Record<string, number> // frequences des jeux comprises dans la bande (cle : Hz)
}
export type RdsNames = Record<string, { ps: string }>
export interface Collecting { done: number; total: number; freq_hz: number | null; found: number }

/** Nom RDS memorise pour une frequence (a 50 kHz pres). */
export function nameNear(names: RdsNames, freq_hz: number): string | undefined {
  let best: string | undefined
  let gap = 50_001
  for (const [k, v] of Object.entries(names)) {
    const d = Math.abs(Number(k) - freq_hz)
    if (d < gap) { gap = d; best = v.ps }
  }
  return best
}

export interface ScanRequest { band: string; lo_mhz?: number; hi_mhz?: number; mode?: string; seconds: number }

/** Frequence lisible : au moins 3 decimales, plus si besoin (PMR446 : 446,00625). */
export const mhz = (hz: number) => {
  const v = hz / 1e6
  const s = v.toFixed(5).replace(/0{1,2}$/, '')
  return s.replace('.', ',')
}
const num = (s: string) => Number(s.replace(',', '.'))

export function Scanner({ result, scanning, current, names, collecting, onScan, onListen, onAdd, onCollect, onCancelCollect }: {
  result: ScanResult | null
  names: RdsNames
  collecting: Collecting | null
  onCollect: (freqs_hz: number[]) => void
  onCancelCollect: () => void
  scanning: boolean
  current: number | undefined
  onScan: (r: ScanRequest) => void
  onListen: (freq_hz: number, mode: string, label: string) => void
  onAdd: (channel: string, mode: string, label?: string) => void
}) {
  const [bands, setBands] = useState<Band[]>([])
  const [modes, setModes] = useState<Record<string, string>>({})
  const [key, setKey] = useState('fm')
  const [seconds, setSeconds] = useState(8)
  const [lo, setLo] = useState('')
  const [hi, setHi] = useState('')
  const [customMode, setCustomMode] = useState('nfm')
  const [manual, setManual] = useState('')
  const [manualMode, setManualMode] = useState('am')

  useEffect(() => {
    api<{ bands: Band[]; modes: Record<string, string> }>('/api/radio/bands')
      .then((d) => { setBands(d.bands); setModes(d.modes) }).catch(() => {})
  }, [])

  const chosen = bands.find((b) => b.key === key)
  const custom = key === 'custom'
  const canScan = !scanning && (!custom || (num(lo) > 0 && num(hi) > num(lo)))
  const scan = () => onScan(custom ? { band: 'custom', lo_mhz: num(lo), hi_mhz: num(hi), mode: customMode, seconds }
    : { band: key, seconds })
  const resultMode = result?.band.mode ?? 'am'
  const nameOf = (a: Active) => (resultMode === 'wfm' ? nameNear(names, a.freq_hz) : undefined)
  const unnamed = resultMode === 'wfm' && result ? result.active.filter((a) => !a.known && !nameOf(a)) : []

  return (
    <Card title="Scanner" className="radio-scan">
      <div className="scan-form">
        <label>Bande<select value={key} onChange={(e) => setKey(e.target.value)}>
          {bands.map((b) => <option key={b.key} value={b.key}>{b.label}</option>)}
          <option value="custom">Plage personnalisée…</option>
        </select></label>
        <label>Durée<select value={seconds} onChange={(e) => setSeconds(Number(e.target.value))}>
          {[4, 8, 15, 30].map((s) => <option key={s} value={s}>{s} s</option>)}</select></label>
        <button className="plan" disabled={!canScan} onClick={scan}>{scanning ? `Scan… (${seconds} s)` : 'Scanner'}</button>
        {custom && <>
          <label>De (MHz)<input className="mono" placeholder="150" value={lo} onChange={(e) => setLo(e.target.value)} /></label>
          <label>À (MHz)<input className="mono" placeholder="152" value={hi} onChange={(e) => setHi(e.target.value)} /></label>
          <label>Mode<select value={customMode} onChange={(e) => setCustomMode(e.target.value)}>
            {Object.entries(modes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        </>}
      </div>
      {chosen && !custom && <p className="hint scan-note">{mhz(chosen.lo_hz)} – {mhz(chosen.hi_hz)} MHz · {modes[chosen.mode] ?? chosen.mode}
        {chosen.note ? ` · ${chosen.note}` : ''}</p>}

      {result && (
        <div className="scan-result">
          <div className="sub">{result.band.label} : {result.active.length} fréquence{result.active.length > 1 ? 's' : ''} active{result.active.length > 1 ? 's' : ''} en {result.seconds} s</div>
          {collecting ? (
            <div className="collect">
              <span>Recherche des noms : {collecting.done + 1}/{collecting.total}
                {collecting.freq_hz ? ` · ${mhz(collecting.freq_hz)} MHz` : ''} · {collecting.found} trouvé{collecting.found > 1 ? 's' : ''}</span>
              <button className="ghost small" onClick={onCancelCollect}>Arrêter</button>
            </div>
          ) : unnamed.length > 0 && (
            <div className="collect">
              <button className="ghost" onClick={() => onCollect(unnamed.map((a) => a.freq_hz))}>
                Récupérer les noms ({unnamed.length} station{unnamed.length > 1 ? 's' : ''}, ≈ {Math.ceil(unnamed.length * 6 / 60)} min max)</button>
            </div>
          )}
          {result.active.length === 0
            ? <p className="hint">Rien au-dessus du bruit.</p>
            : <div className="chan-list scan-list">{result.active.map((a) => {
                const mode = a.known?.mode ?? resultMode
                const label = a.known ? `${a.known.label} · ${a.known.set}` : nameOf(a) ?? 'dans aucun jeu'
                return (
                  <div key={a.freq_hz} className="chan-row">
                    <button className={current === a.freq_hz ? 'chan chan-on' : 'chan'}
                      onClick={() => onListen(a.freq_hz, mode, a.known?.label ?? nameOf(a) ?? `${mhz(a.freq_hz)} MHz`)}>
                      <span className="chan-name mono">{mhz(a.freq_hz)}</span>
                      <span className="chan-label">{label}</span>
                      <span className="mono sub">+{a.above_floor_db.toFixed(0)} dB</span>
                    </button>
                    {!a.known && <button className="ghost small chan-del" title="Ajouter à un jeu"
                      onClick={() => onAdd(mhz(a.freq_hz), mode, nameOf(a))}>+</button>}
                  </div>
                )
              })}</div>}
        </div>
      )}

      <div className="manual">
        <label>Fréquence libre (MHz)<input className="mono" placeholder="ex. 105,1" value={manual} onChange={(e) => setManual(e.target.value)} /></label>
        <label>Mode<select value={manualMode} onChange={(e) => setManualMode(e.target.value)}>
          {Object.entries(modes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <button className="plan" disabled={!(num(manual) > 0)}
          onClick={() => onListen(Math.round(num(manual) * 1e6), manualMode, `${manual} MHz`)}>Écouter</button>
      </div>
    </Card>
  )
}
