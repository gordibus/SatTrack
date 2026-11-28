import { useEffect, useState } from 'react'
import { api } from '../api'
import { Card } from './Card'

export interface Antenna {
  id: string; name: string; lo_hz: number; hi_hz: number; directional: boolean; gain_dbi: number; note: string; builtin: boolean
}
interface State { connected: Antenna | null; antennas: Antenna[] }
interface BandResult { key: string; label: string; lo_mhz: number; hi_mhz: number; level_db: number; verdict: 'bon' | 'faible' | 'rien'; declared: boolean }
interface TestResult { antenna?: Antenna | null; at?: number; bands?: BandResult[] }

const band = (a: Antenna) => `${a.lo_hz / 1e6}–${a.hi_hz / 1e6} MHz`
const num = (s: string) => Number(s.replace(',', '.'))

/** Antennes disponibles et antenne branchee (data/antennas.json). */
export function Antennas() {
  const [state, setState] = useState<State | null>(null)
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState({ name: '', lo: '', hi: '', directional: false, gain: '0' })
  const [test, setTest] = useState<TestResult>({})
  const [testing, setTesting] = useState(false)

  const run = (p: Promise<State>) => p.then((s) => { setState(s); setError('') }).catch((e) => setError((e as Error).message))
  useEffect(() => {
    run(api<State>('/api/antennas'))
    api<TestResult>('/api/antennas/test').then(setTest).catch(() => {})
  }, [])
  const runTest = async () => {
    setTesting(true)
    try { setTest(await api<TestResult>('/api/antennas/test', {})); setError('') }
    catch (e) { setError((e as Error).message) }
    finally { setTesting(false) }
  }

  if (!state) return null
  const add = async () => {
    await run(api<State>('/api/antennas', {
      name: form.name, lo_mhz: num(form.lo), hi_mhz: num(form.hi), directional: form.directional, gain_dbi: num(form.gain) || 0,
    }))
    setForm({ name: '', lo: '', hi: '', directional: false, gain: '0' })
    setAdding(false)
  }

  return (
    <Card title="Antennes" className="antennas" aside={
      <button className="ghost small" onClick={() => setAdding(!adding)}>{adding ? 'Fermer' : '+ Antenne'}</button>}>
      {error && <p className="note">{error}</p>}
      <div className="ant-list">
        {state.antennas.map((a) => {
          const on = state.connected?.id === a.id
          return (
            <div key={a.id} className={on ? 'ant-row ant-on' : 'ant-row'}>
              <label className="ant-pick">
                <input type="radio" name="antenna" checked={on}
                  onChange={() => run(api<State>('/api/antennas/connected', { id: a.id }, 'PUT'))} />
                <span>
                  <span className="ant-name">{a.name}</span>
                  <span className="sub mono">{band(a)} · {a.directional ? 'directive, à pointer' : 'omnidirectionnelle'}
                    {a.gain_dbi ? ` · ${a.gain_dbi} dBi` : ''}</span>
                  {a.note && <span className="sub">{a.note}</span>}
                </span>
              </label>
              <button className="ghost small chan-del" title="Retirer de la liste"
                onClick={() => { if (window.confirm(`Retirer « ${a.name} » ?`)) run(api<State>(`/api/antennas/${a.id}`, {}, 'DELETE')) }}>✕</button>
            </div>
          )
        })}
      </div>
      {!state.connected && <p className="note">Aucune antenne branchée déclarée : coche celle qui est sur le HackRF.</p>}
      <div className="ant-test">
        <button className="plan" disabled={testing} onClick={runTest}>{testing ? 'Mesure en cours (10 s)…' : "Tester l'antenne"}</button>
        <span className="hint">Mesure la FM, la TNT, la 4G et le WiFi. Arrête le radar et l'écoute radio.</span>
      </div>
      {test.bands && (
        <div className="ant-bands">
          {test.bands.map((b) => (
            <div key={b.key} className="ant-band" title={`${b.lo_mhz}–${b.hi_mhz} MHz`}>
              <span className="ant-band-name">{b.label}<span className="sub mono"> {b.lo_mhz}–{b.hi_mhz}</span></span>
              <span className="ant-bar"><span className={`ant-fill ant-${b.verdict}`} style={{ width: `${Math.max(2, Math.min(100, (b.level_db / 35) * 100))}%` }} /></span>
              <span className="mono ant-level">+{b.level_db.toFixed(0)} dB</span>
              <span className={`tag tag-dec ${b.verdict === 'bon' ? '' : b.verdict === 'faible' ? 'tag-warn' : 'tag-autre'}`}>{b.verdict}</span>
            </div>
          ))}
          {test.antenna && test.bands.some((b) => b.declared && b.verdict === 'rien') &&
            <p className="note">La bande déclarée pour « {test.antenna.name} » couvre des zones où rien n'est reçu : vérifie le branchement ou corrige sa bande.</p>}
        </div>
      )}
      {adding && (
        <div className="set-form">
          <label>Nom<input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
          <label>De (MHz)<input className="mono" value={form.lo} onChange={(e) => setForm({ ...form, lo: e.target.value })} /></label>
          <label>À (MHz)<input className="mono" value={form.hi} onChange={(e) => setForm({ ...form, hi: e.target.value })} /></label>
          <label>Gain (dBi)<input className="mono" value={form.gain} onChange={(e) => setForm({ ...form, gain: e.target.value })} /></label>
          <label className="check"><input type="checkbox" checked={form.directional}
            onChange={(e) => setForm({ ...form, directional: e.target.checked })} />Directive</label>
          <button className="plan" disabled={!form.name.trim() || !(num(form.hi) > num(form.lo))} onClick={add}>Ajouter</button>
        </div>
      )}
    </Card>
  )
}
