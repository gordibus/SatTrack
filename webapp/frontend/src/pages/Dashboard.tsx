import { useEffect, useState } from 'react'
import { api } from '../api'
import type { Antenna } from '../components/Antennas'
import { Card, Field } from '../components/Card'
import { MountChain } from '../components/MountChain'
import { MountPad } from '../components/MountPad'
import { SkyDial } from '../components/SkyDial'
import { StatusPill, type Tone } from '../components/StatusPill'
import type { MountState, Status } from '../types'

const MOUNT_TONE: Record<MountState, [Tone, string]> = {
  connecte: ['ok', 'Connectée'],
  'en mouvement': ['warn', 'En mouvement'],
  deconnecte: ['off', 'Déconnectée'],
  occupe: ['warn', 'Port occupé'],
  'non configure': ['idle', 'Non configurée'],
  inconnu: ['idle', 'Vérification…'],
}

function cardinal(az: number): string {
  const names = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSO', 'SO', 'OSO', 'O', 'ONO', 'NO', 'NNO']
  return names[Math.round(az / 22.5) % 16]
}

interface AntennaInfo { connected: Antenna | null }

/** Antenne declaree comme branchee sur le HackRF (reglee dans Config). */
function AntennaCard({ onConfigure }: { onConfigure: () => void }) {
  const [info, setInfo] = useState<AntennaInfo | null>(null)
  useEffect(() => { api<AntennaInfo>('/api/antennas').then(setInfo).catch(() => {}) }, [])
  const a = info?.connected ?? null
  return (
    <Card title="Antenne" className="area-antenna" aside={
      <StatusPill tone={a ? 'ok' : info ? 'warn' : 'idle'} label={a ? 'Déclarée' : info ? 'À déclarer' : 'Vérification…'} />}>
      {a ? (
        <div className="fields">
          <Field label="Branchée" value={a.name} />
          <Field label="Bande" value={`${a.lo_hz / 1e6}–${a.hi_hz / 1e6} MHz`} mono />
          <Field label="Type" value={a.directional ? 'Directive' : 'Omnidirectionnelle'} />
        </div>
      ) : info && <p className="note">Aucune antenne déclarée : les passages hors bande ne peuvent pas être signalés.</p>}
      <button className="ghost small ant-config" onClick={onConfigure}>Changer ou tester</button>
    </Card>
  )
}

export function Dashboard({ status, onConfigure }: { status: Status | null; onConfigure: () => void }) {
  if (!status) {
    return <p className="empty">En attente du backend…</p>
  }
  const { mount, sdr, usb } = status
  const adapter = usb?.devices.find((d) => d.key === 'mount_adapter')
  const usbChecked = Boolean(usb?.checked_at)
  const [tone, label] = MOUNT_TONE[mount.state] ?? MOUNT_TONE.inconnu
  const connected = mount.state === 'connecte' || mount.state === 'en mouvement'

  return (
    <div className="dash">
      <Card title="Monture EXOS-II" className="area-mount" aside={<StatusPill tone={tone} label={label} />}>
        <div className="mount">
          <SkyDial azimuth={connected ? mount.azimuth_deg : null} elevation={connected ? mount.elevation_deg : null} />
          <div className="mount-readout">
            <div className="big">
              <span className="big-label">Azimut</span>
              <span className="big-value mono">
                {connected && mount.azimuth_deg !== null ? `${mount.azimuth_deg.toFixed(1)}°` : '—'}
              </span>
              <span className="big-sub">{connected && mount.azimuth_deg !== null ? cardinal(mount.azimuth_deg) : ''}</span>
            </div>
            <div className="big">
              <span className="big-label">Hauteur</span>
              <span className="big-value mono">
                {connected && mount.elevation_deg !== null ? `${mount.elevation_deg.toFixed(1)}°` : '—'}
              </span>
            </div>
          </div>
        </div>
        <MountChain mount={mount} adapter={adapter} checked={usbChecked} />
        <div className="fields">
          <Field label="Port" value={mount.port || '—'} mono />
          <Field label="AR / Dec" mono value={
            connected && mount.ra_hours !== null && mount.dec_deg !== null
              ? `${mount.ra_hours.toFixed(3)} h / ${mount.dec_deg >= 0 ? '+' : ''}${mount.dec_deg.toFixed(2)}°`
              : '—'
          } />
          <Field label="Lieu enregistré" mono value={
            mount.site_lat_deg !== null && mount.site_lon_deg !== null
              ? `${mount.site_lat_deg.toFixed(3)}° N, ${mount.site_lon_deg.toFixed(3)}° E`
              : '—'
          } />
        </div>
        {mount.detail && <p className="note">{mount.detail}</p>}
        <p className="hint">Position lue dans le repère de la monture : elle n'est juste que si le zéro a été calé plein nord à l'allumage.</p>
      </Card>

      <MountPad mount={mount} />

      <Card title="HackRF One" className="area-hackrf" aside={
        <StatusPill tone={sdr.hackrf_connected ? 'ok' : sdr.checked_at ? 'off' : 'idle'}
          label={sdr.hackrf_connected ? 'Connecté' : sdr.checked_at ? 'Déconnecté' : 'Vérification…'} />
      }>
        <div className="fields">
          <Field label="Firmware" value={sdr.hackrf_firmware || '—'} mono />
        </div>
        {!sdr.hackrf_connected && sdr.checked_at && <p className="note">Vérifier le câble USB (hackrf_info ne le voit pas).</p>}
      </Card>

      <AntennaCard onConfigure={onConfigure} />

      <Card title="RTL-SDR" className="area-rtl" aside={
        <StatusPill tone={sdr.rtlsdr_connected ? 'ok' : 'idle'}
          label={sdr.rtlsdr_connected ? `${sdr.rtlsdr_count} clé(s)` : 'Absent'} />
      }>
        <div className="fields">
          <Field label="Périphériques" value={sdr.rtlsdr_count} mono />
        </div>
      </Card>

      <Card title="Pilotes USB" className="area-drivers" aside={
        usb?.error ? <StatusPill tone="warn" label="Erreur" /> : !usbChecked ? <StatusPill tone="idle" label="Vérification…" /> : undefined
      }>
        {usb?.error && <p className="note">{usb.error}</p>}
        <ul className="drivers">
          {(usb?.devices ?? []).map((d) => (
            <li key={d.key} className="driver">
              <div className="driver-head">
                <span className="driver-name">{d.label}</span>
                <StatusPill tone={!d.present ? (d.key === 'rtlsdr' ? 'idle' : 'off') : d.working ? 'ok' : 'warn'}
                  label={!d.present ? 'Absent' : d.working ? 'OK' : d.problem || 'Problème'} />
              </div>
              {d.present && (
                <div className="driver-meta mono">
                  {d.driver ? `${d.driver.provider} ${d.driver.version}${d.driver.date ? ` · ${d.driver.date}` : ''}` : 'aucun pilote'}
                  {d.port && ` · ${d.port}`}
                </div>
              )}
            </li>
          ))}
        </ul>
      </Card>

      <Card title="Station" className="area-station">
        <div className="fields">
          <Field label="Latitude" mono value={status.station.latitude_deg?.toFixed(4) ?? '—'} />
          <Field label="Longitude" mono value={status.station.longitude_deg?.toFixed(4) ?? '—'} />
          <Field label="Altitude" mono value={status.station.elevation_m !== undefined ? `${status.station.elevation_m} m` : '—'} />
        </div>
      </Card>
    </div>
  )
}
