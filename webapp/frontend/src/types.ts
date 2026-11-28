// Miroir de la reponse de GET /api/status (webapp/backend/main.py).

export type MountState = 'connecte' | 'en mouvement' | 'deconnecte' | 'occupe' | 'non configure' | 'inconnu'

export interface MountStatus {
  port: string
  state: MountState
  detail: string
  azimuth_deg: number | null
  elevation_deg: number | null
  ra_hours: number | null
  dec_deg: number | null
  site_lat_deg: number | null
  site_lon_deg: number | null
  checked_at: string
  action: string | null
  last_result: string
  last_result_at: string
}

export interface SdrStatus {
  hackrf_connected: boolean
  hackrf_firmware: string
  rtlsdr_connected: boolean
  rtlsdr_count: number
  checked_at: string
}

export interface UsbDevice {
  key: 'mount_adapter' | 'hackrf' | 'rtlsdr'
  label: string
  present: boolean
  name: string
  working: boolean
  problem: string
  port: string | null
  driver: { provider: string; version: string; date: string; inf: string } | null
  nodes: string[]
}

export interface UsbStatus {
  supported: boolean
  devices: UsbDevice[]
  error: string | null
  checked_at: string
}

export interface Station {
  station_name?: string
  latitude_deg?: number
  longitude_deg?: number
  elevation_m?: number
}

export interface Status {
  station: Station
  mount: MountStatus
  sdr: SdrStatus
  usb: UsbStatus
  server_time: string
}
