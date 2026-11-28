"""Backend serie pour la monture equatoriale Bresser EXOS-II (protocole binaire proprietaire).

Protocole determine par reverse-engineering (source : indi-bresserexos2) :
- Trame 13 octets : header 0x55 0xAA 0x01 0x09 + commande (1B) + args (8B)
- Coordonnees equatoriales (AR en heures decimales, Dec en degres decimaux)
- Debit serie : 9600 bauds, 8N1
- Le mount envoie des trames 0xFF en continu avec sa position courante

Ce backend implemente le protocole CommandBackend (typage structurel) defini dans
rotator.py. Il convertit les commandes AZ/EL de RotatorController en AR/Dec
en utilisant les coordonnees de l'observateur et l'heure UTC courante.
"""

import datetime
import math
import re
import struct
import time
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from satrx.tracking.passes import TrajectoryPoint

# Trame header fixe (firmware v2.3)
_FRAME_HEADER: bytes = bytes([0x55, 0xAA, 0x01, 0x09])
_FRAME_SIZE: int = 13
_PAYLOAD_SIZE: int = 8

# Identifiants de commande
_CMD_STOP: int = 0x1D
_CMD_PARK: int = 0x1E
_CMD_GET_SITE_LOCATION: int = 0x1F  # declenche les rapports de position 0xFF
_CMD_DISCONNECT: int = 0x22
_CMD_GOTO: int = 0x23
_CMD_SET_SITE_LOCATION: int = 0x25
_CMD_SET_DATE_TIME: int = 0x26
_CMD_POSITION_REPORT: int = 0xFF

BAUD_RATE: int = 9600
MIN_FRAME_INTERVAL_S: float = 0.5
# Parking vers le pole celeste (angle horaire 0) : la raquette limite l'axe AR a
# [-12 h, 12 h[ autour du sud, avec la butee au nord sous le pole (= home). Depuis le
# pole, toute cible est a moins de 12 h d'AR, sans le quasi-tour complet qu'impose
# un depart depuis home. Dec 89 plutot que 90 : l'AR reste defini.
POLE_PARK_DEC_DEG: float = 89.0
# Rapport rotation reelle / rotation annoncee de l'axe AR (1.0 = aucune correction).
# Un gyroscope de telephone avait suggere 0.95 (19/10/2026), mais les azimuts lus a
# l'oeil collent a la monture non corrigee (est : 95 lu / 93.9 annonce, sud : 189 /
# 188.3) : le lacet mesure autour de la verticale n'est pas l'azimut de l'antenne
# quand l'axe AR est incline. A ne changer que sur mesure directe de l'azimut.
RA_AXIS_SCALE: float = 1.0
# La raquette refuse (sans rien repondre) tout GOTO qu'elle croit sous son horizon.
# Une cible amplifiee qui y tomberait est rapprochee de home jusqu'a cette hauteur.
MOUNT_MIN_EL_DEG: float = 1.0
# Sans mouvement rapporte pendant ce delai apres un GOTO, il est considere refuse.
GOTO_REFUSED_AFTER_S: float = 15.0
# Course AR maximale de la raquette depuis home (butee au nord sous le pole).
_RA_TRAVEL_MAX_H: float = 24.0 - 1e-3

_RE_AZEL = re.compile(r"AZ\s*(?P<az>[\d.]+)\s+EL\s*(?P<el>[\d.]+)")


# ---------------------------------------------------------------------------
# Construction de trames binaires
# ---------------------------------------------------------------------------

def build_goto_frame(ra_hours: float, dec_deg: float) -> bytes:
    """Construit une trame GOTO de 13 octets.

    ra_hours : AR en heures decimales [0, 24[
    dec_deg  : declinaison en degres [-90, 90]
    """
    if not 0.0 <= ra_hours < 24.0:
        raise ValueError(f"AR hors plage [0, 24[ : {ra_hours}")
    if not -90.0 <= dec_deg <= 90.0:
        raise ValueError(f"Dec hors plage [-90, 90] : {dec_deg}")
    payload = struct.pack("<ff", ra_hours, dec_deg)
    return _FRAME_HEADER + bytes([_CMD_GOTO]) + payload


def build_stop_frame() -> bytes:
    """Trame STOP (arret immediat du slew)."""
    return _FRAME_HEADER + bytes([_CMD_STOP]) + bytes(_PAYLOAD_SIZE)


def build_park_frame() -> bytes:
    """Trame PARK (retour en position initiale)."""
    return _FRAME_HEADER + bytes([_CMD_PARK]) + bytes(_PAYLOAD_SIZE)


def build_disconnect_frame() -> bytes:
    """Trame DISCONNECT (arret propre de l'echange serie)."""
    return _FRAME_HEADER + bytes([_CMD_DISCONNECT]) + bytes(_PAYLOAD_SIZE)


def build_get_site_location_frame() -> bytes:
    """Trame GET_SITE_LOCATION (0x1F).

    Envoyer cette trame apres la connexion serie pour declencher les rapports
    de position 0xFF en continu par la monture (sequence d'init obligatoire).
    """
    return _FRAME_HEADER + bytes([_CMD_GET_SITE_LOCATION]) + bytes(_PAYLOAD_SIZE)


def build_set_site_location_frame(lat_deg: float, lon_deg: float) -> bytes:
    """Trame SET_SITE_LOCATION (0x25) : longitude puis latitude, float32 LE.

    lon_deg positif vers l'est. Sans site valide la raquette croit etre a 0/0
    et refuse les GOTO qu'elle juge sous son horizon.
    """
    if not -90.0 <= lat_deg <= 90.0:
        raise ValueError(f"Latitude hors plage [-90, 90] : {lat_deg}")
    if not -180.0 <= lon_deg <= 180.0:
        raise ValueError(f"Longitude hors plage [-180, 180] : {lon_deg}")
    return _FRAME_HEADER + bytes([_CMD_SET_SITE_LOCATION]) + struct.pack("<ff", lon_deg, lat_deg)


def build_set_date_time_frame(local_time: datetime.datetime, standard_offset_hours: int) -> bytes:
    """Trame SET_DATE_TIME (0x26) : heure locale + (offset UTC standard + 12).

    local_time est l'heure murale (heure d'ete comprise). standard_offset_hours
    est l'offset du fuseau HORS heure d'ete (+1 pour la France) : la raquette
    retranche elle-meme l'heure d'ete. Verifie sur la monture le 2026-10-05 :
    avec l'offset d'ete (+2) son temps sideral est faux d'une heure, soit ~11 deg
    d'erreur d'azimut ; avec +1 la position home se lit AZ 0.00 / EL 0.00.
    Non verifie en heure d'hiver : refaire le controle du home apres le changement.
    """
    if not -12 <= standard_offset_hours <= 14:
        raise ValueError(f"Offset UTC hors plage [-12, 14] : {standard_offset_hours}")
    offset_hours = standard_offset_hours
    return _FRAME_HEADER + bytes([
        _CMD_SET_DATE_TIME,
        local_time.year // 100,
        local_time.year % 100,
        local_time.month,
        local_time.day,
        local_time.hour,
        local_time.minute,
        local_time.second,
        offset_hours + 12,
    ])


def parse_position_frame(data: bytes) -> tuple[float, float]:
    """Decode une trame de rapport de position (0xFF) en (AR_heures, Dec_deg).

    Leve ValueError si la trame est invalide ou n'est pas un rapport de position.
    """
    if len(data) < _FRAME_SIZE:
        raise ValueError(f"Trame trop courte : {len(data)} octets (attendu {_FRAME_SIZE})")
    if data[:4] != _FRAME_HEADER:
        raise ValueError(f"Header invalide : {data[:4].hex()}")
    if data[4] != _CMD_POSITION_REPORT:
        raise ValueError(f"Commande inattendue : 0x{data[4]:02X} (attendu 0xFF)")
    ra, dec = struct.unpack_from("<ff", data, offset=5)
    return float(ra), float(dec)


# ---------------------------------------------------------------------------
# Conversion de coordonnees horizontales <-> equatoriales
# ---------------------------------------------------------------------------

def _julian_date(utc: datetime.datetime) -> float:
    """Calcule la date julienne depuis un datetime UTC."""
    a = (14 - utc.month) // 12
    y = utc.year + 4800 - a
    m = utc.month + 12 * a - 3
    jdn = (utc.day + (153 * m + 2) // 5 + 365 * y
           + y // 4 - y // 100 + y // 400 - 32045)
    frac = ((utc.hour - 12) / 24.0 + utc.minute / 1440.0
            + utc.second / 86400.0 + utc.microsecond / 86_400_000_000.0)
    return float(jdn) + frac


def _local_sidereal_time(lon_deg: float, utc: datetime.datetime) -> float:
    """Temps sidereal local en heures decimales.

    lon_deg positif vers l'est (ex: Paris ~ +2.35).
    """
    jd = _julian_date(utc)
    t = (jd - 2451545.0) / 36525.0
    gmst_deg = (280.46061837
                + 360.98564736629 * (jd - 2451545.0)
                + 0.000387933 * t * t
                - t * t * t / 38710000.0) % 360.0
    lst_hours = (gmst_deg / 15.0 + lon_deg / 15.0) % 24.0
    return lst_hours


def azel_to_radec(
    az_deg: float,
    el_deg: float,
    lat_deg: float,
    lon_deg: float,
    utc: datetime.datetime,
) -> tuple[float, float]:
    """Convertit coordonnees horizontales (AZ/EL) en equatoriales (AR/Dec).

    Retourne (ra_hours, dec_deg). Leve ValueError si el_deg hors [-90, 90].
    """
    if not -90.0 <= el_deg <= 90.0:
        raise ValueError(f"Elevation hors plage : {el_deg}")

    az = math.radians(az_deg)
    el = math.radians(el_deg)
    lat = math.radians(lat_deg)

    sin_dec = (math.sin(el) * math.sin(lat)
               + math.cos(el) * math.cos(lat) * math.cos(az))
    dec_rad = math.asin(max(-1.0, min(1.0, sin_dec)))

    # cos(lat) au numerateur : derive de la formule standard atan2(sin(H), cos(H))
    # ou sin(H) = -sin(Az)*cos(alt)/cos(dec) et cos(H) = [...]/cos(lat)/cos(dec).
    # Apres simplification par cos(dec) > 0, il reste cos(lat) au numerateur.
    ha_rad = math.atan2(
        -math.sin(az) * math.cos(el) * math.cos(lat),
        math.sin(el) - math.sin(lat) * sin_dec,
    )

    lst_hours = _local_sidereal_time(lon_deg, utc)
    ra_hours = (lst_hours - math.degrees(ha_rad) / 15.0) % 24.0

    return ra_hours, math.degrees(dec_rad)


def azel_to_hour_angle(az_deg: float, el_deg: float, lat_deg: float) -> float:
    """Angle horaire (heures) d'une direction AZ/EL, ramene dans [-12, 12[.

    C'est l'intervalle dans lequel la raquette garde l'axe AR (mesure le
    2026-10-19) : le nord sous le pole vaut -12 h, et passer de +11.9 h a
    -11.9 h lui fait faire un tour complet par l'autre cote.
    """
    az = math.radians(az_deg)
    el = math.radians(el_deg)
    lat = math.radians(lat_deg)
    sin_dec = math.sin(el) * math.sin(lat) + math.cos(el) * math.cos(lat) * math.cos(az)
    ha_hours = math.degrees(math.atan2(
        -math.sin(az) * math.cos(el) * math.cos(lat),
        math.sin(el) - math.sin(lat) * sin_dec,
    )) / 15.0
    return ha_hours - 24.0 if ha_hours >= 12.0 else ha_hours


def avoid_lower_meridian_crossing(
    trajectory: "list[TrajectoryPoint]",
    lat_deg: float,
) -> "tuple[list[TrajectoryPoint], Optional[float]]":
    """Adapte une trajectoire pour que la monture ne franchisse jamais le nord sous le pole.

    Si le passage franchit cette ligne, seule la partie la plus longue au-dessus
    de 5 deg est suivie ; sur l'autre partie l'antenne reste immobile au bord de
    la partie suivie. Retourne (trajectoire adaptee, instant du franchissement en
    secondes, ou None si le passage ne la franchit pas).
    """
    from satrx.tracking.passes import TrajectoryPoint

    if not trajectory:
        return [], None
    hour_angles = [azel_to_hour_angle(p.azimuth_deg, p.elevation_deg, lat_deg) for p in trajectory]
    segments: list[list[int]] = [[0]]
    for i in range(1, len(trajectory)):
        if abs(hour_angles[i] - hour_angles[i - 1]) > 12.0:
            segments.append([i])
        else:
            segments[-1].append(i)
    if len(segments) == 1:
        return list(trajectory), None

    best = max(segments, key=lambda seg: sum(trajectory[i].elevation_deg >= 5.0 for i in seg))
    first, last = best[0], best[-1]
    adapted = []
    for i, p in enumerate(trajectory):
        held = trajectory[first] if i < first else trajectory[last] if i > last else p
        adapted.append(TrajectoryPoint(p.seconds_from_start, held.elevation_deg, held.azimuth_deg))
    return adapted, trajectory[segments[1][0]].seconds_from_start


def radec_to_azel(
    ra_hours: float,
    dec_deg: float,
    lat_deg: float,
    lon_deg: float,
    utc: datetime.datetime,
) -> tuple[float, float]:
    """Convertit coordonnees equatoriales (AR/Dec) en horizontales (AZ/EL).

    Retourne (az_deg, el_deg). Angle horaire calcule depuis le TSL courant.
    """
    lst_hours = _local_sidereal_time(lon_deg, utc)
    ha_rad = math.radians((lst_hours - ra_hours) * 15.0)
    dec = math.radians(dec_deg)
    lat = math.radians(lat_deg)

    sin_el = (math.sin(dec) * math.sin(lat)
              + math.cos(dec) * math.cos(lat) * math.cos(ha_rad))
    el_rad = math.asin(max(-1.0, min(1.0, sin_el)))

    # Formule explicite issue de Meeus (conv. Az depuis Nord, sens horaire) :
    # sin(Az) = -sin(H)*cos(dec)/cos(alt), cos(Az) = [sin(dec)-sin(lat)*sin(alt)]/[cos(lat)*cos(alt)]
    # Apres simplification par cos(alt) > 0.
    az_rad = math.atan2(
        -math.cos(dec) * math.sin(ha_rad),
        math.sin(dec) * math.cos(lat) - math.cos(dec) * math.cos(ha_rad) * math.sin(lat),
    )
    az_deg = math.degrees(az_rad) % 360.0

    return az_deg, math.degrees(el_rad)


# ---------------------------------------------------------------------------
# Backend EXOS-II
# ---------------------------------------------------------------------------

class ExosIIBackend:
    """Backend CommandBackend pour la monture Bresser EXOS-II.

    Traduit les commandes AZ/EL textuelles du RotatorController en trames
    binaires AR/Dec envoyees sur le port serie de la monture.

    Parametres
    ----------
    port         : chemin du port serie (ex: '/dev/ttyUSB0')
    observer_lat : latitude de l'observateur en degres decimaux
    observer_lon : longitude de l'observateur en degres decimaux (+ vers l'est)
    baud_rate    : debit serie (defaut 9600)
    timeout      : timeout de lecture en secondes
    """

    def __init__(
        self,
        port: str,
        observer_lat: float,
        observer_lon: float,
        baud_rate: int = BAUD_RATE,
        timeout: float = 2.0,
        ra_axis_scale: float = RA_AXIS_SCALE,
    ) -> None:
        self._port = port
        self._lat = observer_lat
        self._lon = observer_lon
        self._baud = baud_rate
        self._timeout = timeout
        self._serial: Optional[Any] = None
        self.min_frame_interval_s = MIN_FRAME_INTERVAL_S
        self._last_send = 0.0
        self.ra_axis_scale = ra_axis_scale
        self.last_goto_clamped = False

    def _ra_travel(self, ra_hours: float, utc: datetime.datetime) -> tuple[float, float]:
        """(course AR depuis home en heures, temps sideral local) pour une AR donnee."""
        lst = _local_sidereal_time(self._lon, utc)
        travel = (lst - ra_hours + 12.0) % 24.0
        if travel > 24.0 - 0.05:
            # Juste avant home (glissement, arrondi) : course legerement negative.
            travel -= 24.0
        return travel, lst

    def to_mount_ra(
        self, ra_hours: float, utc: datetime.datetime, dec_deg: Optional[float] = None
    ) -> float:
        """AR vraie -> AR a envoyer, course depuis home divisee par ra_axis_scale.

        Au-dela de la butee (cible reelle hors de portee) la course est plafonnee.
        Avec dec_deg, la course est aussi reduite pour que la monture ne croie pas
        la cible sous son horizon (elle ignorerait le GOTO) ; self.last_goto_clamped
        l'indique.
        """
        self.last_goto_clamped = False
        if self.ra_axis_scale == 1.0:
            return ra_hours
        travel, lst = self._ra_travel(ra_hours, utc)
        wanted = min(travel / self.ra_axis_scale, _RA_TRAVEL_MAX_H)
        if dec_deg is not None and self._believed_el(wanted, dec_deg) < MOUNT_MIN_EL_DEG:
            # Entre la course vraie (cible au-dessus de l'horizon) et la course
            # amplifiee, on garde la plus longue que la monture accepte encore.
            lo, hi = travel, wanted
            if self._believed_el(lo, dec_deg) >= MOUNT_MIN_EL_DEG:
                for _ in range(30):
                    mid = (lo + hi) / 2.0
                    if self._believed_el(mid, dec_deg) >= MOUNT_MIN_EL_DEG:
                        lo = mid
                    else:
                        hi = mid
            wanted = lo
            self.last_goto_clamped = True
        return (lst - (wanted - 12.0)) % 24.0

    def _believed_el(self, travel_h: float, dec_deg: float) -> float:
        """Hauteur que la monture attribue a une course AR (depuis home) et une Dec."""
        ha, d, p = (math.radians((travel_h - 12.0) * 15.0), math.radians(dec_deg), math.radians(self._lat))
        return math.degrees(math.asin(math.sin(d) * math.sin(p) + math.cos(d) * math.cos(p) * math.cos(ha)))

    def from_mount_ra(self, ra_hours: float, utc: datetime.datetime) -> float:
        """AR rapportee par la monture -> AR vraiment pointee."""
        if self.ra_axis_scale == 1.0:
            return ra_hours
        travel, lst = self._ra_travel(ra_hours, utc)
        return (lst - (travel * self.ra_axis_scale - 12.0)) % 24.0

    def connect(self) -> None:
        """Ouvre le port serie et demarre les rapports de position.

        RTS et DTR doivent etre asserts pour que la monture accepte les trames.
        Le site et la date/heure sont envoyes d'abord (comme indi-bresserexos2) :
        sans eux la raquette reste a lat/lon 0/0 et ignore les GOTO.
        GET_SITE_LOCATION (0x1F) est ensuite envoye : la monture repond avec
        0xFE (coordonnees du site) puis commence a emettre des 0xFF en continu.
        """
        import serial
        self._serial = serial.Serial(
            self._port,
            baudrate=self._baud,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=self._timeout,
            rtscts=False,
            dsrdtr=False,
        )
        self._serial.setRTS(True)
        self._serial.setDTR(True)
        self._send(build_set_site_location_frame(self._lat, self._lon))
        self._send(
            build_set_date_time_frame(datetime.datetime.now(), -time.timezone // 3600)
        )
        self._serial.reset_input_buffer()
        self._send(build_get_site_location_frame())

    def _send(self, frame: bytes) -> None:
        """Ecrit une trame en respectant un ecart minimal avec la precedente.

        La raquette (9600 bauds, firmware 2.3) traite les trames une par une ;
        des trames collees peuvent etre ignorees ou mal interpretees.
        """
        assert self._serial is not None
        wait = self._last_send + self.min_frame_interval_s - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._serial.write(frame)
        self._serial.flush()
        self._last_send = time.monotonic()

    def disconnect(self) -> None:
        """Envoie DISCONNECT puis ferme le port serie."""
        if self._serial is not None:
            s = self._serial
            if getattr(s, "is_open", False):
                self._send(build_disconnect_frame())
                s.close()
        self._serial = None

    def send_command(self, command: str) -> str:
        """Traduit une commande AZ/EL textuelle en trame EXOS-II binaire.

        Formats acceptes :
        - "AZ<az> EL<el>" : slew vers cet azimut/elevation (converti en AR/Dec)
        - "HOME" ou "AZ0.0 EL0.0" : park
        - "STOP" : arret du mouvement

        Retourne "OK" en cas de succes, "ERROR:<detail>" sinon.
        """
        if self._serial is None:
            return "ERROR:non connecte"

        command = command.strip().upper()

        if command == "STOP":
            self._send(build_stop_frame())
            return "OK"

        if command in ("HOME", "PARK"):
            self._send(build_park_frame())
            return "OK"

        m = _RE_AZEL.match(command)
        if not m:
            return f"ERROR:commande inconnue ({command!r})"

        az = float(m.group("az"))
        el = float(m.group("el"))

        utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        try:
            ra, dec = azel_to_radec(az, el, self._lat, self._lon, utc)
        except ValueError as exc:
            return f"ERROR:{exc}"

        try:
            frame = build_goto_frame(self.to_mount_ra(ra, utc, dec), dec)
        except ValueError as exc:
            return f"ERROR:{exc}"

        self._send(frame)
        return "OK"

    def _read_position_report(self, timeout_s: float = 3.0) -> Optional[tuple[float, float]]:
        """Vide le tampon puis retourne le prochain rapport 0xFF frais (AR_h, Dec_deg)."""
        assert self._serial is not None
        self._serial.reset_input_buffer()
        buf = b""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            buf += self._serial.read(_FRAME_SIZE)
            i = buf.find(_FRAME_HEADER)
            while i >= 0 and len(buf) - i >= _FRAME_SIZE:
                frame = buf[i:i + _FRAME_SIZE]
                buf = buf[i + _FRAME_SIZE:]
                if frame[4] == _CMD_POSITION_REPORT:
                    return parse_position_frame(frame)
                i = buf.find(_FRAME_HEADER)
        return None

    def park_at(
        self,
        az_deg: float,
        el_deg: float,
        timeout_s: float = 180.0,
        tolerance_deg: float = 0.5,
    ) -> str:
        """Pointe vers AZ/EL, attend la fin du deplacement puis STOP.

        Le STOP final coupe le suivi sideral : l'antenne reste fixe par rapport
        au sol au lieu de deriver avec le ciel. Retourne "OK" ou "ERROR:<detail>".
        """
        if self._serial is None:
            return "ERROR:non connecte"
        utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        try:
            ra_t, dec_t = azel_to_radec(az_deg, el_deg, self._lat, self._lon, utc)
            # Convergence jugee sur l'AR envoyee : c'est celle que la monture rapporte.
            ra_t = self.to_mount_ra(ra_t, utc, dec_t)
            self._send(build_goto_frame(ra_t, dec_t))
        except ValueError as exc:
            return f"ERROR:{exc}"

        result = "ERROR:timeout - cible non atteinte"
        start = time.monotonic()
        deadline = start + timeout_s
        first: Optional[tuple[float, float]] = None
        moved = False
        while time.monotonic() < deadline:
            report = self._read_position_report()
            if report is None:
                continue
            ra, dec = report
            d_ra_deg = ((ra - ra_t + 12.0) % 24.0 - 12.0) * 15.0 * math.cos(math.radians(dec_t))
            if math.hypot(d_ra_deg, dec - dec_t) <= tolerance_deg:
                result = "OK"
                break
            if first is None:
                first = report
            elif not moved:
                moved = abs(ra - first[0]) >= 0.01 or abs(dec - first[1]) >= 0.05
                if not moved and time.monotonic() - start > GOTO_REFUSED_AFTER_S:
                    # Toujours a la position de depart : la raquette a ignore le GOTO.
                    result = "ERROR:GOTO ignore par la monture (cible crue sous l'horizon ?)"
                    break
        self._send(build_stop_frame())
        return result

    def park_pole(self, timeout_s: float = 240.0) -> str:
        """Gare l'antenne vers le pole celeste (nord, hauteur = latitude) puis STOP.

        Position d'attente a privilegier sur home : la butee AR de la raquette est
        au nord sous le pole, juste a cote de home, et y revenir ou en repartir
        force souvent un quasi-tour complet de l'axe AR. Retourne "OK" ou "ERROR:<detail>".
        """
        if self._serial is None:
            return "ERROR:non connecte"

        utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        # AR = temps sideral local : angle horaire 0, l'axe AR au milieu de sa course.
        ra_t = self.to_mount_ra(_local_sidereal_time(self._lon, utc) % 24.0, utc)
        self._send(build_goto_frame(ra_t, POLE_PARK_DEC_DEG))
        result = "ERROR:timeout - pole non atteint"
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            report = self._read_position_report()
            if report is None:
                continue
            ra, dec = report
            # Distance sur le ciel, comme park_at : pres du pole la raquette s'arrete
            # a ~0.1 h d'AR de la cible, ecart negligeable une fois multiplie par cos(Dec).
            d_ra_deg = ((ra - ra_t + 12.0) % 24.0 - 12.0) * 15.0 * math.cos(math.radians(dec))
            if math.hypot(d_ra_deg, dec - POLE_PARK_DEC_DEG) <= 0.2:
                result = "OK"
                break
        self._send(build_stop_frame())
        return result

    def park_home(self, timeout_s: float = 180.0) -> str:
        """Renvoie la monture a sa position home (plein nord, horizontale) et attend l'arret."""
        if self._serial is None:
            return "ERROR:non connecte"
        self._send(build_park_frame())
        deadline = time.monotonic() + timeout_s
        previous: Optional[tuple[float, float]] = None
        still = 0
        while time.monotonic() < deadline:
            report = self._read_position_report()
            if report is None:
                continue
            if previous is not None:
                # Au repos seule l'AR derive (temps sideral, ~0.0003 h/s).
                moving = abs(report[1] - previous[1]) > 0.01 or abs(report[0] - previous[0]) > 0.002
                still = 0 if moving else still + 1
                if still >= 3:
                    return "OK"
            previous = report
        return "ERROR:timeout - home non atteint"

    def get_position(self) -> str:
        """Lit la prochaine trame de position (0xFF) et la retourne en AZ/EL.

        Retourne "AZ<az> EL<el>" ou "ERROR:<detail>" si aucune trame valide
        n'est recue dans le timeout configure.
        """
        if self._serial is None:
            return "ERROR:non connecte"

        # Consommer les trames jusqu'a trouver un rapport de position 0xFF.
        # La monture peut envoyer d'abord 0xFE (site location) avant les 0xFF.
        for _ in range(8):
            raw = self._serial.read(_FRAME_SIZE)
            if len(raw) < _FRAME_SIZE:
                return "ERROR:timeout - aucune trame recue"
            if len(raw) >= 5 and raw[:4] == _FRAME_HEADER and raw[4] == _CMD_POSITION_REPORT:
                break
        else:
            return "ERROR:aucune trame 0xFF recue"

        try:
            ra, dec = parse_position_frame(raw)
        except ValueError as exc:
            return f"ERROR:{exc}"

        utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        az, el = radec_to_azel(self.from_mount_ra(ra, utc), dec, self._lat, self._lon, utc)
        return f"AZ{az:.1f} EL{el:.1f}"
