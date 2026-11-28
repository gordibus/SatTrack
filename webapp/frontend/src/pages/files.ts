// Types et helpers partages par Decodage, Securite et Archives.

export interface Recording {
  name: string
  size_bytes: number
  satellite_name: string | null
  start_time_utc: string | null
  center_freq_hz: number | null
  sample_rate_hz: number | null
  duration_s: number | null
  gain_db: number | null
  has_sidecar: boolean
  protocol: { name: string; modulation: string; fec: string; frame_sync: string; center_freq_mhz: number } | null
  images: string[]
  readability: { readable: boolean | null; status: string; entropy: number | null } | null
}

export interface Recordings {
  raw_dir: string
  processed_dir: string
  total_bytes: number
  image_count: number
  recordings: Recording[]
}

export function size(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} Go`
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(0)} Mo`
  return `${(bytes / 1024).toFixed(0)} Ko`
}

export const imageUrl = (name: string) => `/api/images/${encodeURIComponent(name)}`

export function captureDate(r: Recording): string {
  const iso = r.start_time_utc
  if (!iso) return '—'
  return new Date(iso).toLocaleString('fr-FR', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}
