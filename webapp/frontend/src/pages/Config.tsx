import { useEffect, useState } from 'react'
import { api } from '../api'
import { Antennas } from '../components/Antennas'
import { Card } from '../components/Card'

type Cfg = Record<string, string | number | boolean>

const SECTIONS: { title: string; fields: { key: string; label: string; kind: 'text' | 'number' | 'bool'; hint?: string; step?: string }[] }[] = [
  { title: 'Station sol', fields: [
    { key: 'station_name', label: 'Nom de la station', kind: 'text' },
    { key: 'latitude_deg', label: 'Latitude (°)', kind: 'number', step: 'any', hint: '-90 à 90, nord positif' },
    { key: 'longitude_deg', label: 'Longitude (°)', kind: 'number', step: 'any', hint: '-180 à 180, est positif' },
    { key: 'elevation_m', label: 'Altitude (m)', kind: 'number', step: 'any' },
  ] },
  { title: 'SDR et gains par défaut', fields: [
    { key: 'default_lna_gain_db', label: 'Gain LNA (dB)', kind: 'number', step: '8', hint: '0 à 40, par pas de 8' },
    { key: 'default_vga_gain_db', label: 'Gain VGA (dB)', kind: 'number', step: '2', hint: '0 à 62, par pas de 2' },
    { key: 'default_amplifier', label: 'Amplificateur +14 dB', kind: 'bool' },
    { key: 'default_sample_rate_msps', label: 'Échantillonnage (MS/s)', kind: 'number', step: 'any', hint: '2,048 pour le LRPT' },
    { key: 'ppm_correction', label: 'Correction PPM du HackRF', kind: 'number', step: '1' },
  ] },
  { title: 'Dossiers et options', fields: [
    { key: 'raw_dir', label: 'Dossier des IQ bruts', kind: 'text' },
    { key: 'processed_dir', label: 'Dossier des images', kind: 'text' },
    { key: 'tle_refresh_hours', label: 'Rafraîchissement TLE (h)', kind: 'number', step: '1' },
  ] },
  { title: 'Monture EXOS-II', fields: [
    { key: 'rotator_port', label: 'Port série', kind: 'text', hint: 'ex. COM3 — vide = pas de monture' },
  ] },
]

export function Config() {
  const [saved, setSaved] = useState<Cfg | null>(null)
  const [defaults, setDefaults] = useState<Cfg | null>(null)
  const [form, setForm] = useState<Cfg | null>(null)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [message, setMessage] = useState<{ tone: 'ok' | 'warn'; text: string } | null>(null)

  useEffect(() => {
    api<{ config: Cfg; defaults: Cfg }>('/api/config').then((d) => { setSaved(d.config); setForm(d.config); setDefaults(d.defaults) })
      .catch((e) => setMessage({ tone: 'warn', text: (e as Error).message }))
  }, [])

  if (!form || !saved) return <p className="empty">Chargement…</p>
  const dirty = JSON.stringify(form) !== JSON.stringify(saved)

  const save = async () => {
    setErrors({})
    const body: Cfg = {}
    for (const s of SECTIONS) for (const f of s.fields) {
      const v = form[f.key]
      body[f.key] = f.kind === 'number' ? (v === '' ? NaN : Number(v)) : v
    }
    try {
      const res = await fetch('/api/config', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const data = await res.json()
      if (!res.ok) {
        setErrors(data.detail?.errors ?? {})
        setMessage({ tone: 'warn', text: 'Rien n\'a été enregistré : corrige les champs en rouge.' })
        return
      }
      setSaved(data.config); setForm(data.config)
      setMessage({ tone: 'ok', text: 'Configuration enregistrée dans data/config.json. Le TUI la relira à son prochain lancement.' })
    } catch (e) {
      setMessage({ tone: 'warn', text: (e as Error).message })
    }
  }

  return (
    <div className="page">
      {message && <p className={message.tone === 'ok' ? 'banner banner-ok' : 'banner banner-warn'}>{message.text}</p>}
      <div className="config-grid">
        {SECTIONS.map((s) => (
          <Card key={s.title} title={s.title}>
            <div className="form">
              {s.fields.map((f) => (
                <label key={f.key} className={errors[f.key] ? 'form-row form-bad' : 'form-row'}>
                  <span className="form-label">{f.label}</span>
                  {f.kind === 'bool' ? (
                    <input type="checkbox" checked={Boolean(form[f.key])} onChange={(e) => setForm({ ...form, [f.key]: e.target.checked })} />
                  ) : (
                    <input className="mono" type={f.kind === 'number' ? 'number' : 'text'} step={f.step}
                      value={String(form[f.key] ?? '')} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
                  )}
                  {(errors[f.key] || f.hint) && <span className={errors[f.key] ? 'form-err' : 'form-hint'}>{errors[f.key] ?? f.hint}</span>}
                </label>
              ))}
            </div>
          </Card>
        ))}
        <Antennas />
      </div>
      <div className="config-actions">
        <button className="plan air-start" disabled={!dirty} onClick={save}>Enregistrer</button>
        <button className="ghost" disabled={!dirty} onClick={() => { setForm(saved); setErrors({}) }}>Annuler les modifications</button>
        <button className="ghost" onClick={() => defaults && setForm({ ...defaults })}>Valeurs par défaut</button>
      </div>
    </div>
  )
}
